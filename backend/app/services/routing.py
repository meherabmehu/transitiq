"""Online routing engine: strategies A-F (docs/evaluation.md §2), legal alternatives, ETA
with uncertainty, coordinated recommendations with an assignment ledger, rerouting.

Strategy definitions (unchanged from docs/evaluation.md):

| Id | Edge cost | Prediction | Coordination | Fairness cap |
| A | length | no | no | no |
| B | latest observed travel time | no | no | no |
| C | time-dependent predicted travel time | yes | no | no |
| D | current marginal cost with anticipated load | no | yes | no |
| E | predicted marginal cost with anticipated load | yes | yes | no |
| F | as E, subject to ETA <= (1 + eps) ETA_fastest | yes | yes | yes |

Hard constraints (direction, OSM-prohibited turns, access rules, closures, endpoints,
continuity) are enforced by :class:`app.routing.graph.RoutingGraph`; every returned route
is re-validated before it leaves the service. Soft objectives never override them.

"Anticipated load" is the flow (veh/h) that earlier recommendations of this process put on
each edge (the ledger). A recommendation is not an adoption: the ledger records
``recommended`` assignments and counts them as load until they expire or are released;
``accepted`` is set only when a client confirms it. The ledger is process-local (single
worker; see backend/docs/architecture_decisions.md).
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from app.core.errors import AppError
from app.data.context import DatasetContext
from app.domains.base import ServiceStatus
from app.domains.routing import (
    ALTERNATIVES_INFO,
    OPTIMIZATION_INFO,
    ROUTES_INFO,
    AlternativeRoutesRequest,
    LineString,
    OptimizationPlan,
    OptimizationRequest,
    RouteMode,
    RouteOption,
    RouteRequest,
    RouteResponse,
)
from app.routing.graph import RoutingGraph
from app.services.state import TrafficState

STRATEGIES = ("A", "B", "C", "D", "E", "F")
PREDICTIVE = {"C", "E", "F"}
COORDINATED = {"D", "E", "F"}
DEFAULT_EPSILON = 0.15           # predicted detour cap of strategy F (docs/evaluation.md §7)
MAX_DETOUR_RATIO = 1.6           # alternatives: ETA <= 1.6 x the fastest
MAX_OVERLAP = 0.8                # alternatives: shared length <= 80 %
LEDGER_WINDOW_S = 900.0          # a recommended vehicle counts as load for the next 15 min
REROUTE_MIN_GAIN = 0.10          # switch only if >= 10 % and >= 60 s faster
REROUTE_MIN_GAIN_S = 60.0
REROUTE_COOLDOWN_S = 300.0
#: Travel-time formula bias measured in Phase 1.6 (docs/final_calibration_report.md):
#: +14 % while queues grow, -6 % while they clear. Used as the structural ETA band.
ETA_BIAS_LOW, ETA_BIAS_HIGH = 1 / 1.14, 1 / 0.94


def _cost_model(tff_s: np.ndarray, capacity_vph: np.ndarray):
    """Shared assignment core if present (backend/app/intelligence), else a BPR fallback."""
    try:
        from app.intelligence.costs import EdgeCostModel  # type: ignore

        return EdgeCostModel(tff_s=tff_s, capacity_vph=capacity_vph), "app.intelligence.costs.EdgeCostModel"
    except Exception:  # noqa: BLE001 - module optional during integration
        return _BPR(tff_s, capacity_vph), "bpr_fallback(alpha=0.15,beta=4)"


class _BPR:
    def __init__(self, tff_s: np.ndarray, capacity_vph: np.ndarray, alpha: float = 0.15, beta: float = 4.0):
        self.tff, self.cap, self.a, self.b = tff_s, np.maximum(capacity_vph, 1.0), alpha, beta

    def factor(self, flow_vph: np.ndarray) -> np.ndarray:
        x = np.clip(np.nan_to_num(flow_vph, nan=0.0, posinf=0.0), 0, None) / self.cap
        return 1 + self.a * x ** self.b

    def marginal_factor(self, flow_vph: np.ndarray) -> np.ndarray:
        x = np.clip(np.nan_to_num(flow_vph, nan=0.0, posinf=0.0), 0, None) / self.cap
        return 1 + self.a * (1 + self.b) * x ** self.b


@dataclass
class Assignment:
    assignment_id: str
    request_key: str
    strategy: str
    edges: tuple[int, ...]
    vehicles: float
    created_wall: float
    expires_wall: float
    status: str = "recommended"


class AssignmentLedger:
    """Thread-safe record of recommended routes; load never goes negative."""

    def __init__(self, n_edges: int) -> None:
        self.n = n_edges
        self._lock = threading.RLock()
        self._items: dict[str, Assignment] = {}
        self._by_key: dict[str, str] = {}

    def _expire(self, now: float) -> None:
        for aid in [a for a, x in self._items.items() if x.expires_wall <= now and x.status != "released"]:
            self._items[aid].status = "expired"
            self._by_key.pop(self._items[aid].request_key, None)
        if len(self._items) > 20_000:
            for aid in [a for a, x in self._items.items() if x.status in ("expired", "released")]:
                self._items.pop(aid, None)

    def load_vph(self) -> np.ndarray:
        now = time.time()
        with self._lock:
            self._expire(now)
            load = np.zeros(self.n)
            for a in self._items.values():
                if a.status in ("recommended", "accepted"):
                    np.add.at(load, list(a.edges), a.vehicles * 3600.0 / LEDGER_WINDOW_S)
            return np.maximum(load, 0.0)

    def find(self, request_key: str) -> Assignment | None:
        with self._lock:
            self._expire(time.time())
            aid = self._by_key.get(request_key)
            return self._items.get(aid) if aid else None

    def add(self, request_key: str, strategy: str, edges: tuple[int, ...], vehicles: float,
            ttl_s: float) -> Assignment:
        now = time.time()
        with self._lock:
            old = self.find(request_key)
            if old is not None:            # idempotent: one live assignment per request key
                old.status = "released"
                self._by_key.pop(request_key, None)
            a = Assignment(uuid.uuid4().hex[:16], request_key, strategy, edges, float(vehicles), now,
                           now + max(60.0, min(ttl_s, 3 * 3600.0)))
            self._items[a.assignment_id] = a
            self._by_key[request_key] = a.assignment_id
            return a

    def set_status(self, assignment_id: str, status: str) -> Assignment:
        with self._lock:
            a = self._items.get(assignment_id)
            if a is None:
                raise AppError(404, "NOT_FOUND", "unknown assignment", {"assignment_id": assignment_id})
            if a.status in ("expired", "released") and status != "released":
                raise AppError(409, "CONFLICT", f"assignment is {a.status}", {"assignment_id": assignment_id})
            a.status = status
            if status == "released":
                self._by_key.pop(a.request_key, None)
            return a

    def report(self) -> dict[str, Any]:
        with self._lock:
            self._expire(time.time())
            counts: dict[str, int] = {}
            for a in self._items.values():
                counts[a.status] = counts.get(a.status, 0) + 1
            load = self.load_vph()
            return {"assignments": counts, "edges_with_load": int((load > 0).sum()),
                    "total_anticipated_vph": round(float(load.sum()), 1),
                    "window_s": LEDGER_WINDOW_S, "scope": "process-local (single worker)"}


Predictor = Callable[[int, int], "tuple[np.ndarray, np.ndarray, np.ndarray, str] | None"]


@dataclass
class RoutingEngine:
    ctx: DatasetContext
    graph: RoutingGraph
    state: TrafficState
    predictor: Predictor | None = None   # (interval, horizon_min) -> (speed, lower, upper, model)
    ledger: AssignmentLedger = field(init=False)

    def __post_init__(self) -> None:
        self.ledger = AssignmentLedger(self.graph.n)
        self.cost_model, self.cost_model_name = _cost_model(self.graph.tff_s, self.graph.capacity_vph)
        self._reroute_last: dict[str, float] = {}
        self._lock = threading.Lock()
        self._cand_cache: dict[tuple, list[tuple[int, ...]]] = {}

    # ---- inputs ---------------------------------------------------------------------------
    def interval_for(self, departure) -> int:
        if departure is None:
            return self.ctx.clock.current_interval()
        return self.ctx.interval_of(departure)

    def predicted_tt(self, interval: int, horizon: int, base_tt: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, str]:
        """Predicted edge times (point, low, high) for a horizon; current times if unavailable."""
        if self.predictor is not None:
            try:
                out = self.predictor(interval, horizon)
            except AppError:
                out = None
            if out is not None:
                sp, lo, hi, model = out
                L = self.graph.length_m

                def tt(v: np.ndarray) -> np.ndarray:
                    v = np.where(np.isfinite(v) & (v > 0.5), v, np.nan)
                    t = L / v * 3.6
                    return np.where(np.isfinite(t), np.maximum(t, self.graph.tff_s), base_tt)

                closed = ~np.isfinite(base_tt)
                p, low, high = tt(sp), tt(hi), tt(lo)   # higher speed -> lower time
                for a in (p, low, high):
                    a[closed] = np.inf
                return p, low, high, model
        return base_tt, base_tt, base_tt, "current_observed (prediction unavailable)"

    def weights(self, strategy: str, interval: int) -> tuple[np.ndarray, dict]:
        snap = self.state.snapshot(interval)
        base = snap.tt_route
        meta: dict[str, Any] = {"interval": interval}
        if strategy == "A":
            w = np.where(np.isfinite(base), self.graph.length_m, np.inf)
            meta["cost"] = "length_m"
        elif strategy == "B":
            w, meta["cost"] = base, "observed travel time (s)"
        else:
            if strategy in PREDICTIVE:
                w, _, _, model = self.predicted_tt(interval, 15, base)
                meta["prediction_model"] = model
            else:
                w = base
            if strategy in COORDINATED:
                flow = np.nan_to_num(snap.flow_vph, nan=0.0) + self.ledger.load_vph()
                w = w * self._marginal_factor(flow) / self._factor(np.nan_to_num(snap.flow_vph, nan=0.0))
                meta["cost"] = "marginal travel time with anticipated load (s)"
            else:
                meta["cost"] = "predicted travel time (s)"
        return w, meta

    def _factor(self, flow: np.ndarray) -> np.ndarray:
        cm = self.cost_model
        if hasattr(cm, "factor"):
            return cm.factor(flow)
        return np.maximum(cm.time(flow) / self.graph.tff_s, 1.0)

    def _marginal_factor(self, flow: np.ndarray) -> np.ndarray:
        cm = self.cost_model
        if hasattr(cm, "marginal_factor"):
            return cm.marginal_factor(flow)
        return np.maximum(cm.marginal(flow) / self.graph.tff_s, 1.0)

    # ---- ETA ------------------------------------------------------------------------------
    def eta(self, edges: tuple[int, ...], interval: int) -> dict[str, Any]:
        """Time-dependent ETA: each edge uses the forecast for the time it is entered."""
        snap = self.state.snapshot(interval)
        base = snap.tt_route
        horizons = {}
        for h in (5, 15, 30):
            horizons[h] = self.predicted_tt(interval, h, base)
        t = lo = hi = 0.0
        used = set()
        for e in edges:
            if t < 150:
                p = l_ = u = base[e]
                used.add("current")
            else:
                h = 5 if t < 600 else (15 if t < 1350 else 30)
                p, l_, u = (horizons[h][0][e], horizons[h][1][e], horizons[h][2][e])
                used.add(f"+{h}min:{horizons[h][3]}")
            t, lo, hi = t + p, lo + l_, hi + u
        tff = float(self.graph.tff_s[list(edges)].sum())
        observed = float(np.mean([snap.tt_route_source[e] == "observed" for e in edges]))
        low, high = min(lo, t) * ETA_BIAS_LOW, max(hi, t) * ETA_BIAS_HIGH
        width = (high - low) / max(t, 1.0)
        reliability = "high" if observed > 0.95 and width < 0.3 else ("medium" if observed > 0.8 and width < 0.6 else "low")
        return {"eta_s": t, "eta_low_s": low, "eta_high_s": high, "eta_free_flow_s": tff,
                "observed_share": observed, "reliability": reliability, "sources": sorted(used)}

    # ---- candidate generation -------------------------------------------------------------
    def candidates(self, o: int, d: int, interval: int, k: int, closed: frozenset[int]) -> list[tuple[int, ...]]:
        """Diverse legal candidates on current times; cached per (OD, interval, closures, k)."""
        snap = self.state.snapshot(interval)
        key = (o, d, interval, closed, k, snap.live_incidents.get("_key"))
        with self._lock:
            hit = self._cand_cache.get(key)
        if hit is not None:
            return hit
        out = self._candidates(o, d, interval, k, closed)
        with self._lock:
            if len(self._cand_cache) > 5000:
                self._cand_cache.clear()
            self._cand_cache[key] = out
        return out

    def _candidates(self, o: int, d: int, interval: int, k: int, closed: frozenset[int]) -> list[tuple[int, ...]]:
        w, _ = self.weights("B", interval)
        routes = self.graph.k_shortest(o, d, w, max(k, 3), banned_edges=closed, max_candidates=k + 3)
        if not routes:
            return []
        best = routes[0].cost
        out: list[tuple[int, ...]] = []
        for r in routes:
            if r.cost > MAX_DETOUR_RATIO * best:
                break
            if any(self.graph.overlap(r.edges, x) > MAX_OVERLAP for x in out):
                continue
            out.append(r.edges)
            if len(out) >= k:
                break
        return out

    def resolve(self, origin, destination) -> tuple[int, int, dict]:
        o, do = self.graph.snap(origin.lat, origin.lon, "origin")
        d, dd = self.graph.snap(destination.lat, destination.lon, "destination")
        if o == d:
            raise AppError(422, "VALIDATION_ERROR", "origin and destination snap to the same node",
                           {"node": o})
        return o, d, {"origin_node": o, "origin_snap_m": round(do, 1),
                      "destination_node": d, "destination_snap_m": round(dd, 1)}

    def plan(self, o: int, d: int, interval: int, strategy: str, n_alt: int, *,
             epsilon: float = DEFAULT_EPSILON, record: bool = False, request_key: str | None = None,
             vehicles: float = 1.0) -> dict[str, Any]:
        snap = self.state.snapshot(interval)
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed))
        w, meta = self.weights(strategy, interval)
        primary = self.graph.shortest(o, d, w, banned_edges=closed)
        if primary is None:
            return {"routes": [], "recommended_index": None, "fairness_fallback": False,
                    "reason": "no legal route between the snapped points under current closures",
                    "meta": meta}
        cands = [primary.edges] + [c for c in self.candidates(o, d, interval, n_alt + 2, closed)
                                   if c != primary.edges]
        uniq: list[tuple[int, ...]] = []
        for c in cands:
            if c not in uniq and not any(self.graph.overlap(c, x) > 0.98 for x in uniq):
                uniq.append(c)
        infos = [self.eta(c, interval) for c in uniq]
        fastest = int(np.argmin([x["eta_s"] for x in infos]))
        eta_fast = infos[fastest]["eta_s"]
        load = self.ledger.load_vph()
        flow = np.nan_to_num(snap.flow_vph, nan=0.0)
        base = snap.tt_route
        mf_full = self._marginal_factor(flow + load) / self._factor(flow)
        marg = []
        for c in uniq:
            ix = list(c)
            marg.append(float(np.sum(np.where(np.isfinite(base[ix]), base[ix] * mf_full[ix], np.inf))))
        fairness_fallback = False
        if strategy in COORDINATED:
            feasible = [i for i, x in enumerate(infos)
                        if strategy != "F" or x["eta_s"] <= (1 + epsilon) * eta_fast + 1e-9]
            choice = min(feasible, key=lambda i: marg[i])
            if strategy == "F" and feasible == [fastest] and len(uniq) > 1:
                fairness_fallback = True
        elif strategy == "A":
            choice = int(np.argmin([self.graph.length_m[list(c)].sum() for c in uniq]))
        else:
            choice = 0 if strategy == "B" else fastest
        order = [choice] + [i for i in range(len(uniq)) if i != choice][: max(0, n_alt - 1)]
        routes = []
        for rank, i in enumerate(order):
            c = uniq[i]
            problems = self.graph.validate(c, o, d, closed)
            if problems:   # defensive: never return an illegal route
                continue
            lvl = snap.congestion_level[list(c)]
            info = infos[i]
            ut = self.graph.u_turns(c)
            expl = self._explain(strategy, rank, info, eta_fast, marg[i], marg[fastest], ut, lvl)
            routes.append({"edges": c, "info": info, "marginal_s": marg[i],
                           "detour_pct": (info["eta_s"] / eta_fast - 1) * 100,
                           "max_congestion": int(lvl.max()) if (lvl >= 0).any() else None,
                           "u_turn_nodes": ut, "explanation": expl,
                           "distance_m": float(self.graph.length_m[list(c)].sum())})
        assignment = None
        if record and routes and strategy in COORDINATED:
            assignment = self.ledger.add(request_key or uuid.uuid4().hex, strategy, routes[0]["edges"],
                                         vehicles, routes[0]["info"]["eta_s"] + LEDGER_WINDOW_S)
        return {"routes": routes, "recommended_index": 0 if routes else None,
                "fairness_fallback": fairness_fallback, "reason": None, "meta": meta,
                "assignment": assignment, "fastest_eta_s": eta_fast}

    def _explain(self, strategy, rank, info, eta_fast, marg, marg_fast, uturns, lvl) -> str:
        parts = []
        if rank == 0:
            parts.append({"A": "shortest legal distance", "B": "fastest on current observed travel times",
                          "C": "fastest on predicted travel times",
                          "D": "lowest marginal network cost given anticipated load (no prediction)",
                          "E": "lowest predicted marginal network cost given anticipated load",
                          "F": f"lowest predicted marginal network cost within +{DEFAULT_EPSILON:.0%} of the fastest ETA"}[strategy])
        else:
            parts.append("alternative")
        d = info["eta_s"] - eta_fast
        parts.append(f"ETA {info['eta_s'] / 60:.1f} min ({'+' if d >= 0 else ''}{d / 60:.1f} min vs fastest)")
        if marg_fast and math.isfinite(marg) and math.isfinite(marg_fast):
            parts.append(f"network cost {marg / max(marg_fast, 1e-9) * 100 - 100:+.0f}% vs fastest route")
        if (lvl >= 3).any():
            parts.append(f"{int((lvl >= 3).sum())} heavily congested segment(s)")
        if uturns:
            parts.append(f"includes {len(uturns)} U-turn(s); U-turn legality is not covered by OSM data")
        if info["reliability"] != "high":
            parts.append(f"ETA reliability {info['reliability']}")
        return "; ".join(parts)

    def to_response(self, result: dict, interval: int, snap_meta: dict, strategy: str) -> RouteResponse:
        opts = []
        for r in result["routes"]:
            i = r["info"]
            opts.append(RouteOption(
                road_ids=[self.graph.road_id[e] for e in r["edges"]],
                geometry=LineString(coordinates=self.graph.route_geometry(r["edges"])),
                distance_m=round(r["distance_m"], 1), eta_s=round(i["eta_s"], 1),
                eta_free_flow_s=round(i["eta_free_flow_s"], 1),
                predicted_detour_pct=round(r["detour_pct"], 2),
                marginal_network_cost_s=round(r["marginal_s"], 1) if math.isfinite(r["marginal_s"]) else None,
                max_predicted_congestion=r["max_congestion"], explanation=r["explanation"],
                eta_low_s=round(i["eta_low_s"], 1), eta_high_s=round(i["eta_high_s"], 1),
                reliability=i["reliability"], legal=True, u_turn_nodes=r["u_turn_nodes"],
                eta_sources=i["sources"],
            ))
        a = result.get("assignment")
        return RouteResponse(
            as_of=self.ctx.timestamp_of(interval).to_pydatetime(), stale=False,
            recommended_index=result["recommended_index"], fairness_fallback=result["fairness_fallback"],
            routes=opts, reason=result["reason"], strategy=strategy,
            assignment_id=a.assignment_id if a else None, snapping=snap_meta,
            cost_basis=result["meta"].get("cost"), prediction_model=result["meta"].get("prediction_model"),
            time_basis="replay", dataset_version=self.ctx.version, synthetic=True,
            limitations=["ETA band includes the measured travel-time formula bias (+14 % / -6 %)",
                         "legal coverage limited to OSM-mapped restrictions",
                         "traffic is replayed synthetic V2.1 history, not live Dhaka traffic"],
        )


def strategy_for(request: RouteRequest) -> str:
    if request.strategy:
        return request.strategy
    return {RouteMode.FASTEST: "C", RouteMode.BALANCED: "E", RouteMode.COOPERATIVE: "F"}[request.mode]


def request_key(request: Any, strategy: str, o: int, d: int) -> str:
    sid = getattr(request, "session_id", None) or uuid.uuid4().hex
    return hashlib.sha256(f"{sid}|{o}|{d}|{strategy}".encode()).hexdigest()[:32]


class RoutingServiceImpl:
    info = ROUTES_INFO
    implementation = "turn-aware-edge-graph strategies A-F"

    def __init__(self, engine: RoutingEngine) -> None:
        self.engine = engine

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE if self.engine.predictor else ServiceStatus.DEGRADED

    def recommend(self, request: RouteRequest) -> RouteResponse:
        eng = self.engine
        strategy = strategy_for(request)
        o, d, snap_meta = eng.resolve(request.origin, request.destination)
        interval = eng.interval_for(request.departure_time)
        key = request_key(request, strategy, o, d)
        res = eng.plan(o, d, interval, strategy, request.alternatives, record=True, request_key=key,
                       epsilon=request.fairness_epsilon if request.fairness_epsilon is not None else DEFAULT_EPSILON)
        return eng.to_response(res, interval, snap_meta, strategy)

    def compare(self, request: RouteRequest) -> dict[str, Any]:
        eng = self.engine
        o, d, snap_meta = eng.resolve(request.origin, request.destination)
        interval = eng.interval_for(request.departure_time)
        out = {}
        for s in STRATEGIES:
            r = eng.plan(o, d, interval, s, 1)
            out[s] = eng.to_response(r, interval, snap_meta, s).model_dump(mode="json")
        return {"strategies": out, "snapping": snap_meta, "note": "no ledger entries are recorded for comparisons"}

    def validate_route(self, road_ids: list[str]) -> dict[str, Any]:
        g = self.engine.graph
        unknown = [r for r in road_ids if r not in self.engine.ctx.sim_index]
        if unknown:
            return {"legal": False, "problems": [f"unknown road {u}" for u in unknown[:10]]}
        edges = [self.engine.ctx.sim_index[r] for r in road_ids]
        snap = self.engine.state.snapshot()
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed))
        problems = g.validate(edges, closed=closed)
        return {"legal": not problems, "problems": problems, "u_turn_nodes": g.u_turns(edges),
                "policy": g.coverage()}

    def reroute(self, road_ids: list[str], position_index: int, session_id: str | None,
                strategy: str = "B") -> dict[str, Any]:
        """Re-plan from the current edge; switch only with a clear gain and after a cooldown."""
        eng = self.engine
        unknown = [r for r in road_ids if r not in eng.ctx.sim_index]
        if unknown or not 0 <= position_index < len(road_ids):
            raise AppError(422, "VALIDATION_ERROR", "invalid route or position", {"unknown": unknown[:5]})
        edges = tuple(eng.ctx.sim_index[r] for r in road_ids)
        rest = edges[position_index:]
        interval = eng.ctx.clock.current_interval()
        snap = eng.state.snapshot(interval)
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed))
        cur_blocked = [eng.graph.road_id[e] for e in rest if e in closed]
        cur = eng.eta(rest, interval)["eta_s"] if not cur_blocked else math.inf
        o, d = int(eng.graph.source[rest[0]]), int(eng.graph.target[rest[-1]])
        w, _ = eng.weights(strategy, interval)
        cand = eng.graph.shortest(o, d, w, banned_edges=closed)
        now = time.time()
        key = session_id or "anonymous"
        last = eng._reroute_last.get(key)
        decision, reason = "keep", "current route remains acceptable"
        new_eta = eng.eta(cand.edges, interval)["eta_s"] if cand else math.inf
        if cand is None and cur_blocked:
            decision, reason = "no_route", "current route blocked and no legal alternative"
        elif cand is not None and cand.edges != rest:
            gain = cur - new_eta
            if cur_blocked:
                decision, reason = "switch", f"current route blocked at {cur_blocked[0]}"
            elif last is not None and now - last < REROUTE_COOLDOWN_S:
                reason = f"cooldown: last switch {now - last:.0f} s ago (min {REROUTE_COOLDOWN_S:.0f} s)"
            elif gain >= max(REROUTE_MIN_GAIN * cur, REROUTE_MIN_GAIN_S):
                decision, reason = "switch", f"saves {gain:.0f} s ({gain / cur:.0%})"
            else:
                reason = f"gain {gain:.0f} s below threshold (>= {REROUTE_MIN_GAIN:.0%} and >= {REROUTE_MIN_GAIN_S:.0f} s)"
        if decision == "switch":
            eng._reroute_last[key] = now
        return {"decision": decision, "reason": reason,
                "current_eta_s": None if not math.isfinite(cur) else round(cur, 1),
                "new_eta_s": None if not math.isfinite(new_eta) else round(new_eta, 1),
                "new_road_ids": [eng.graph.road_id[e] for e in cand.edges] if decision == "switch" and cand else None,
                "thresholds": {"min_gain_share": REROUTE_MIN_GAIN, "min_gain_s": REROUTE_MIN_GAIN_S,
                               "cooldown_s": REROUTE_COOLDOWN_S}}


class AlternativeRoutesServiceImpl:
    info = ALTERNATIVES_INFO
    implementation = "yen-k-shortest on the turn-aware edge graph"

    def __init__(self, engine: RoutingEngine) -> None:
        self.engine = engine

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    def alternatives(self, request: AlternativeRoutesRequest) -> RouteResponse:
        eng = self.engine
        o, d, snap_meta = eng.resolve(request.origin, request.destination)
        interval = eng.ctx.clock.current_interval()
        snap = eng.state.snapshot(interval)
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed))
        w, meta = eng.weights("B", interval)
        routes = eng.graph.k_shortest(o, d, w, request.max_alternatives, banned_edges=closed,
                                      max_candidates=max(8, 3 * request.max_alternatives))
        kept: list[tuple[int, ...]] = []
        best = routes[0].cost if routes else None
        for r in routes:
            if r.cost > MAX_DETOUR_RATIO * best:
                break
            if any(eng.graph.overlap(r.edges, x) > request.max_overlap for x in kept):
                continue
            kept.append(r.edges)
            if len(kept) >= request.max_alternatives:
                break
        res = {"routes": [], "recommended_index": None, "fairness_fallback": False, "meta": meta,
               "reason": None if kept else "no legal route under current closures"}
        if kept:
            infos = [eng.eta(c, interval) for c in kept]
            fast = min(x["eta_s"] for x in infos)
            for c, info in zip(kept, infos):
                lvl = snap.congestion_level[list(c)]
                ut = eng.graph.u_turns(c)
                res["routes"].append({"edges": c, "info": info, "marginal_s": math.nan,
                                      "detour_pct": (info["eta_s"] / fast - 1) * 100,
                                      "max_congestion": int(lvl.max()) if (lvl >= 0).any() else None,
                                      "u_turn_nodes": ut, "distance_m": float(eng.graph.length_m[list(c)].sum()),
                                      "explanation": eng._explain("B", 1, info, fast, math.nan, math.nan, ut, lvl)})
            res["recommended_index"] = 0
            if len(kept) == 1:
                res["reason"] = "only one legal route satisfies the detour and overlap limits"
        resp = eng.to_response(res, interval, snap_meta, "B")
        return resp


class NetworkOptimizationServiceImpl:
    """Batch (coordinated) assignment: independent vs coordinated recommendations for many
    vehicles, with the predicted network cost of both (volume-delay estimate, not a
    simulation result; the experiments measure the realised effect in the engine)."""

    info = OPTIMIZATION_INFO
    implementation = "incremental marginal-cost assignment with fairness cap"

    def __init__(self, engine: RoutingEngine) -> None:
        self.engine = engine

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    def optimize(self, request: OptimizationRequest) -> OptimizationPlan:
        eng = self.engine
        interval = eng.ctx.clock.current_interval()
        snap = eng.state.snapshot(interval)
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed))
        ods = self._od_batch(request, interval)
        base_flow = np.nan_to_num(snap.flow_vph, nan=0.0)
        tt = snap.tt_route
        horizon_h = request.window_min / 60.0
        results = {}
        for mode in ("independent", "coordinated"):
            load = np.zeros(eng.graph.n)
            assignments = []
            for od in ods:
                cands = eng.candidates(od["o"], od["d"], interval, 4, closed)
                if not cands:
                    assignments.append({**od["public"], "routes": [], "status": "no_legal_route"})
                    continue
                etas = [float(tt[list(c)].sum()) for c in cands]
                fast = int(np.argmin(etas))
                chunks = max(1, min(20, int(math.ceil(od["vehicles"]))))
                per = od["vehicles"] / chunks
                shares = np.zeros(len(cands))
                for _ in range(chunks):
                    if mode == "independent":
                        j = fast
                    else:
                        costs = []
                        mf_full = eng._marginal_factor(base_flow + load) / eng._factor(base_flow)
                        for c, eta in zip(cands, etas):
                            ix = list(c)
                            f = base_flow[ix] + load[ix]
                            mc = float(np.sum(tt[ix] * mf_full[ix]))
                            ok = eta <= (1 + request.fairness_epsilon) * etas[fast] + 1e-9
                            score = (request.weight_travel_time * mc
                                     + request.weight_distance * float(eng.graph.length_m[ix].sum()) / 10.0
                                     + request.weight_congestion * float(np.sum(f / eng.graph.capacity_vph[ix])) * 10.0)
                            costs.append(score if ok else math.inf)
                        j = int(np.argmin(costs))
                    shares[j] += per
                    np.add.at(load, list(cands[j]), per / horizon_h)
                assignments.append({**od["public"], "status": "assigned", "routes": [
                    {"road_ids": [eng.graph.road_id[e] for e in c], "vehicles": round(float(s), 2),
                     "eta_s_current": round(etas[i], 1), "detour_pct": round((etas[i] / etas[fast] - 1) * 100, 2)}
                    for i, (c, s) in enumerate(zip(cands, shares)) if s > 0]})
            flow = base_flow + load
            edge_tt = tt * eng._factor(flow) / eng._factor(base_flow)
            finite = np.isfinite(edge_tt)
            vh = float(np.sum(np.where(finite, load * horizon_h * edge_tt, 0.0)) / 3600.0)
            util = flow / eng.graph.capacity_vph
            results[mode] = {"assignments": assignments, "assigned_vehicle_hours": vh,
                             "max_utilization": float(util[finite].max()),
                             "edges_over_capacity": int((util[finite] > 1.0).sum())}
        ind, coo = results["independent"], results["coordinated"]
        return OptimizationPlan(
            plan_id=uuid.uuid4().hex[:12], as_of=eng.ctx.timestamp_of(interval).to_pydatetime(),
            objective={
                "independent_vehicle_hours_est": round(ind["assigned_vehicle_hours"], 3),
                "coordinated_vehicle_hours_est": round(coo["assigned_vehicle_hours"], 3),
                "independent_edges_over_capacity": ind["edges_over_capacity"],
                "coordinated_edges_over_capacity": coo["edges_over_capacity"],
                "independent_max_utilization": round(ind["max_utilization"], 3),
                "coordinated_max_utilization": round(coo["max_utilization"], 3),
                "fairness_epsilon": request.fairness_epsilon,
            },
            assignments=coo["assignments"],
            independent_assignments=ind["assignments"],
            method="volume-delay estimate on replayed observed state; " + eng.cost_model_name,
            synthetic=True,
        )

    def _od_batch(self, request: OptimizationRequest, interval: int) -> list[dict]:
        eng = self.engine
        z = eng.ctx.table(str((eng.ctx.synthetic_dir / "demand_zones.parquet").relative_to(eng.ctx.repo_root)))
        node = dict(zip(z["zone_id"], z["node_id"].astype("int64")))
        if request.od_pairs:
            out = []
            for p in request.od_pairs:
                if p.origin_zone not in node or p.destination_zone not in node:
                    raise AppError(422, "VALIDATION_ERROR", "unknown zone", {"pair": p.model_dump()})
                out.append({"o": node[p.origin_zone], "d": node[p.destination_zone], "vehicles": p.vehicles,
                            "public": {"origin_zone": p.origin_zone, "destination_zone": p.destination_zone,
                                       "vehicles": p.vehicles}})
            return out
        od = eng.ctx.table(str((eng.ctx.synthetic_dir / "od_demand.parquet").relative_to(eng.ctx.repo_root)),
                           ["timestamp", "origin_zone", "destination_zone", "expected_trips"])
        ts = eng.ctx.timestamp_of(interval)
        n = max(1, request.window_min // 5)
        win = od[(od["timestamp"] >= ts) & (od["timestamp"] < ts + np.timedelta64(n * 5, "m"))]
        g = win.groupby(["origin_zone", "destination_zone"], as_index=False)["expected_trips"].sum()
        g = g[g["origin_zone"] != g["destination_zone"]].nlargest(request.max_od_pairs, "expected_trips")
        share = request.adoption_share
        return [{"o": node[r.origin_zone], "d": node[r.destination_zone],
                 "vehicles": float(r.expected_trips) * share,
                 "public": {"origin_zone": r.origin_zone, "destination_zone": r.destination_zone,
                            "vehicles": round(float(r.expected_trips) * share, 2)}}
                for r in g.itertuples(index=False) if r.origin_zone in node and r.destination_zone in node]
