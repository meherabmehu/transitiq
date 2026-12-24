"""Emergency routing service (F09, F19): E1 / E2 / E3 as defined in docs/evaluation.md.

* **E1 normal routing**: the route a normal vehicle takes (strategy B cost: latest observed
  travel time).
* **E2 emergency-aware routing**: time-dependent predicted travel times (current times when
  no forecast is available), restricted to the road access profile of the vehicle class
  (``emergency_vehicle_profiles.json``, simulation assumptions, not Dhaka operating rules),
  plus up to two legal alternatives.
* **E3 simulated signal priority**: needs an ACTIVE simulation because priority changes the
  delay of cross streets. Online, the service returns only an **upper-bound estimate**: the
  E2 route with the free-flow time on its signal-controlled approaches. Measured E3 effects
  (including the delay imposed on other traffic) come from the engine experiments
  (``experiments/phase2b``). No real traffic signal is controlled.

Destinations are only OSM hospitals that are reachable on the simulated network
(``network_accessible``; 90 of 250). Bed capacity and emergency readiness are not known.
Unreachable requests are reported as unreachable, with the reason; no route is ever invented.

Hospital selection is an **exact one-to-many network search**: one edge-based Dijkstra from
the origin over the turn-aware line graph (current travel times, closures and the vehicle
access profile) reaches every accessible hospital access node at once; every reachable
hospital is then ranked by the time-dependent ETA of its route. The earlier method (the 12
hospitals nearest by straight-line distance, then one search each) is kept as
``method="straight_line_shortlist"`` for comparison only (docs/routing_engine_report.md §10).

Stored results are bounded: at most :data:`RESULT_RETENTION_MAX` responses, each kept for at
most :data:`RESULT_RETENTION_S` seconds of wall-clock time (``GET /emergency/requests/{id}``
returns 404 after that).
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any

import numpy as np

from app.core.errors import AppError
from app.data.context import DatasetContext
from app.domains.base import ServiceStatus
from app.domains.operations import EMERGENCY_INFO, EmergencyRequestCreate, EmergencyResponse
from app.routing.graph import RoutingGraph
from app.services.routing import RoutingEngine

ACCESS_CLASSES = {
    "fire_service": {"trunk", "primary", "secondary", "tertiary",
                     "trunk_link", "primary_link", "secondary_link", "tertiary_link"},
}
SIGNAL_CONTROL = {"signalized", "potentially_signalized"}
#: Size of the straight-line shortlist of the earlier selection method (comparison only).
MAX_CANDIDATE_HOSPITALS = 12
SELECTION_METHODS = ("network", "straight_line_shortlist")
#: Retention of stored emergency responses (count cap and wall-clock age).
RESULT_RETENTION_MAX = 5000
RESULT_RETENTION_S = 24 * 3600.0


class EmergencyServiceImpl:
    info = EMERGENCY_INFO
    implementation = "E1/E2 routing + E3 upper-bound estimate (active-engine E3 in experiments)"

    def __init__(self, ctx: DatasetContext, graph: RoutingGraph, engine: RoutingEngine,
                 retention_max: int = RESULT_RETENTION_MAX, retention_s: float = RESULT_RETENTION_S) -> None:
        self.ctx, self.graph, self.engine = ctx, graph, engine
        h = ctx.table("datasets/supplementary/hospitals.parquet")
        self.hospitals = h[h["network_accessible"]].reset_index(drop=True)
        self.all_hospitals = h
        prof = ctx.json("datasets/supplementary/emergency_vehicle_profiles.json")
        self.profiles = {p["vehicle_class"]: p for p in prof["profiles"]}
        self._results: OrderedDict[str, tuple[float, EmergencyResponse]] = OrderedDict()
        self._lock = threading.Lock()
        self.retention_max, self.retention_s = int(retention_max), float(retention_s)
        self._clock = time.monotonic
        from pyproj import Transformer

        tf = Transformer.from_crs(4326, 32646, always_xy=True)
        self._hx, self._hy = tf.transform(self.hospitals["longitude"].to_numpy(), self.hospitals["latitude"].to_numpy())
        self._tf = tf
        self._h_node = self.hospitals["access_sim_node"].astype("int64").to_numpy()
        self._h_targets = frozenset(int(x) for x in self._h_node)
        names = []
        for r in self.hospitals.itertuples(index=False):
            names.append(r.name_en if isinstance(r.name_en, str) else r.name)
        self._h_name = names

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    def _banned_for(self, vehicle_class: str) -> frozenset[int]:
        allowed = ACCESS_CLASSES.get(vehicle_class)
        if not allowed:
            return frozenset()
        return frozenset(int(i) for i in np.flatnonzero(~np.isin(self.graph.highway_class, list(allowed))))

    def facilities(self, origin_lat: float, origin_lon: float, limit: int = 10) -> dict[str, Any]:
        o, snap_m = self.graph.snap(origin_lat, origin_lon, "origin")
        interval = self.ctx.clock.current_interval()
        rows = self._rank(o, interval, frozenset(), limit)
        return {"origin_node": o, "snap_distance_m": round(snap_m, 1), "facilities": rows,
                "accessible_hospitals": len(self.hospitals), "osm_hospitals": len(self.all_hospitals),
                "selection_method": "exact one-to-many network search over all accessible hospitals",
                "note": "network-accessible OSM hospitals only; capacity and readiness unknown"}

    def _row(self, k: int, o: int, d2: np.ndarray, reachable: bool, eta: float | None,
             cost: float | None, method: str) -> dict[str, Any]:
        h = self.hospitals.iloc[int(k)]
        return {"hospital_id": h["hospital_id"], "name": self._h_name[int(k)],
                "access_node": int(self._h_node[int(k)]), "straight_line_m": round(float(math.sqrt(d2[k])), 0),
                "reachable": reachable, "eta_s": None if eta is None else round(float(eta), 1),
                "network_cost_s": None if cost is None else round(float(cost), 1),
                "emergency_service_status": h["emergency_service_status"], "selection_method": method}

    def _rank(self, o: int, interval: int, banned: frozenset[int], limit: int, *,
              method: str = "network", extra_closed: frozenset[int] = frozenset()) -> list[dict[str, Any]]:
        """Hospitals ranked by time-dependent ETA (unreachable last).

        ``method="network"``: exact one-to-many search over all accessible hospitals.
        ``method="straight_line_shortlist"``: the earlier method (12 nearest by straight line),
        kept for comparison. ``extra_closed`` adds closures on top of the replayed state
        (used by the evaluation of scenario requests).
        """
        if method not in SELECTION_METHODS:
            raise ValueError(f"unknown selection method {method!r}")
        ox, oy = self._tf.transform(*self.graph.node_coord(o))
        d2 = (self._hx - ox) ** 2 + (self._hy - oy) ** 2
        snap = self.engine.state.snapshot(interval)
        w = snap.tt_route
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed)) | banned | extra_closed
        if extra_closed:
            w = w.copy()
            w[list(extra_closed)] = np.inf
        out = []
        if method == "network":
            tree = self.graph.one_to_many(o, w, banned_edges=closed, targets=self._h_targets)
            eta_cache: dict[int, float] = {}
            for k in range(len(self.hospitals)):
                node = int(self._h_node[k])
                if node == o:
                    out.append(self._row(k, o, d2, True, 0.0, 0.0, method))
                    continue
                r = tree.get(node)
                if r is None:
                    out.append(self._row(k, o, d2, False, None, None, method))
                    continue
                if node not in eta_cache:
                    eta_cache[node] = float(self.engine.eta(r.edges, interval)["eta_s"])
                out.append(self._row(k, o, d2, True, eta_cache[node], r.cost, method))
        else:
            for k in np.argsort(d2)[:MAX_CANDIDATE_HOSPITALS]:
                node = int(self._h_node[int(k)])
                r = self.graph.shortest(o, node, w, banned_edges=closed) if node != o else None
                if node == o:
                    out.append(self._row(int(k), o, d2, True, 0.0, 0.0, method))
                elif r is None:
                    out.append(self._row(int(k), o, d2, False, None, None, method))
                else:
                    out.append(self._row(int(k), o, d2, True, float(self.engine.eta(r.edges, interval)["eta_s"]),
                                         r.cost, method))
        out.sort(key=lambda x: (x["eta_s"] is None, x["eta_s"] or 0, x["hospital_id"]))
        return out[:limit]

    def unreachable_reason(self, o: int, interval: int, banned: frozenset[int],
                           extra_closed: frozenset[int] = frozenset()) -> str:
        """Why no accessible hospital is reachable (diagnosis on the same graph, never a route)."""
        snap = self.engine.state.snapshot(interval)
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed)) | extra_closed
        outs = self.graph.out_edges.get(o, [])
        if outs and all(e in closed or e in banned for e in outs):
            if all(e in banned for e in outs) and not all(e in closed for e in outs):
                return "every road leaving the origin is outside the vehicle access profile"
            return "every road leaving the origin is closed"
        w = snap.tt_route.copy()
        if extra_closed:
            w[list(extra_closed)] = np.inf
        no_profile = self.graph.one_to_many(o, w, banned_edges=closed, targets=self._h_targets)
        if banned and no_profile:
            return "hospitals are reachable only over roads outside the vehicle access profile"
        no_closure = self.graph.one_to_many(o, self.graph.tff_s, banned_edges=banned, targets=self._h_targets)
        if no_closure:
            return "current closures cut the origin off from every accessible hospital"
        return "no accessible hospital is connected to the origin on the simulated network"

    def submit(self, request: EmergencyRequestCreate, actor: str) -> EmergencyResponse:
        vclass = request.vehicle_class
        if vclass not in self.profiles:
            raise AppError(422, "VALIDATION_ERROR", "unknown vehicle_class",
                           {"vehicle_class": vclass, "known": sorted(self.profiles)})
        o, snap_m = self.graph.snap(request.origin.lat, request.origin.lon, "origin")
        interval = self.ctx.clock.current_interval()
        banned = self._banned_for(vclass)
        if request.hospital_id:
            sel = self.hospitals[self.hospitals["hospital_id"] == request.hospital_id]
            if sel.empty:
                known = request.hospital_id in set(self.all_hospitals["hospital_id"])
                raise AppError(422, "OUT_OF_COVERAGE",
                               "hospital is not reachable on the simulated network" if known else "unknown hospital",
                               {"hospital_id": request.hospital_id})
            target = {"hospital_id": request.hospital_id, "access_node": int(sel.iloc[0]["access_sim_node"]),
                      "name": sel.iloc[0]["name"]}
            selection = "requested hospital"
        else:
            ranked = [r for r in self._rank(o, interval, banned, len(self.hospitals)) if r["reachable"]]
            if not ranked:
                reason = self.unreachable_reason(o, interval, banned)
                resp = EmergencyResponse(request_id=f"EMR-{uuid.uuid4().hex[:10]}", hospital_id=None, results=[{
                    "strategy": s.value, "status": "unreachable",
                    "reason": "no network-accessible hospital reachable under current closures and access profile: "
                              + reason}
                    for s in request.strategies])
                self._store(resp)
                return resp
            target = ranked[0]
            selection = ("fastest reachable network-accessible hospital by time-dependent ETA "
                         "(exact one-to-many network search, current times)")
        d = int(target["access_node"])
        results = []
        for s in request.strategies:
            results.append(self._strategy(s.value, o, d, interval, vclass, banned))
        resp = EmergencyResponse(request_id=f"EMR-{uuid.uuid4().hex[:10]}", hospital_id=target["hospital_id"],
                                 results=results)
        resp_meta = {"origin_node": o, "snap_distance_m": round(snap_m, 1), "hospital_name": target.get("name"),
                     "selection": selection, "vehicle_class": vclass, "requested_by": actor,
                     "replay_time": self.ctx.timestamp_of(interval).isoformat(), "time_basis": "replay",
                     "profile_note": self.profiles[vclass]["road_access_profile"] + " (simulation assumption)",
                     "hospital_note": "hospital capacity, bed availability and readiness are not known"}
        for r in resp.results:
            r.setdefault("context", resp_meta)
        self._store(resp)
        return resp

    def _strategy(self, s: str, o: int, d: int, interval: int, vclass: str, banned: frozenset[int]) -> dict[str, Any]:
        eng = self.engine
        snap = eng.state.snapshot(interval)
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed))
        if o == d:
            return {"strategy": s, "status": "served", "eta_s": 0.0, "road_ids": [], "note": "origin at hospital access node"}
        if s == "E1":
            w = snap.tt_route
            ban = closed  # a normal vehicle ignores the emergency access profile
        else:
            w, _, _, _ = eng.predicted_tt(interval, 15, snap.tt_route)
            ban = closed | banned
        r = self.graph.shortest(o, d, w, banned_edges=ban)
        if r is None:
            return {"strategy": s, "status": "unreachable",
                    "reason": "no legal route under current closures" + (" and the vehicle access profile" if s != "E1" else "")}
        problems = self.graph.validate(r.edges, o, d, closed)
        if problems:
            return {"strategy": s, "status": "rejected", "reason": "; ".join(problems)}
        info = eng.eta(r.edges, interval)
        out: dict[str, Any] = {
            "strategy": s, "status": "served", "road_ids": [self.graph.road_id[e] for e in r.edges],
            "geometry": {"type": "LineString", "coordinates": self.graph.route_geometry(r.edges)},
            "distance_m": round(float(self.graph.length_m[list(r.edges)].sum()), 1),
            "eta_s": round(info["eta_s"], 1), "eta_low_s": round(info["eta_low_s"], 1),
            "eta_high_s": round(info["eta_high_s"], 1), "eta_free_flow_s": round(info["eta_free_flow_s"], 1),
            "reliability": info["reliability"],
            "u_turn_nodes": self.graph.u_turns(r.edges),
        }
        if s == "E2":
            alts = eng.candidates(o, d, interval, 3, ban)
            out["alternatives"] = [{"road_ids": [self.graph.road_id[e] for e in a],
                                    "eta_s": round(eng.eta(a, interval)["eta_s"], 1)}
                                   for a in alts if a != r.edges][:2]
        if s == "E3":
            ctrl = [e for e in r.edges if self.graph.control_type[e] in SIGNAL_CONTROL]
            saved = float(sum(max(0.0, snap.tt_route[e] - self.graph.tff_s[e]) for e in ctrl))
            out.update({
                "status": "estimate",
                "eta_s": round(max(info["eta_s"] - saved, info["eta_free_flow_s"]), 1),
                "estimate_type": "upper_bound_signal_priority",
                "signal_approaches_on_route": len(ctrl),
                "estimated_saving_s": round(saved, 1),
                "note": "upper bound: free-flow time on signal-controlled approaches; the delay imposed on "
                        "cross traffic is measured only in active-engine experiments; no real signal is controlled",
            })
        return out

    # ---- bounded result store ---------------------------------------------------------------
    def _purge(self, now: float) -> None:
        while self._results:
            rid, (t, _) = next(iter(self._results.items()))
            if now - t <= self.retention_s and len(self._results) <= self.retention_max:
                break
            self._results.pop(rid)

    def _store(self, resp: EmergencyResponse) -> None:
        now = self._clock()
        with self._lock:
            self._results[resp.request_id] = (now, resp)
            self._purge(now)

    def get(self, request_id: str) -> EmergencyResponse:
        with self._lock:
            self._purge(self._clock())
            hit = self._results.get(request_id)
        if hit is None:
            raise AppError(404, "NOT_FOUND", "unknown emergency request", {"request_id": request_id})
        return hit[1]

    def store_stats(self) -> dict[str, Any]:
        with self._lock:
            self._purge(self._clock())
            return {"stored_results": len(self._results), "retention_max": self.retention_max,
                    "retention_s": self.retention_s}

    def dataset_summary(self) -> dict[str, Any]:
        r = self.ctx.table("datasets/supplementary/emergency_requests.parquet")
        return {"requests": len(r), "by_reachability": r["network_reachability"].value_counts().to_dict(),
                "by_vehicle": r["vehicle_type"].value_counts().to_dict(),
                "note": "synthetic requests on test days 26-30; unreachable requests stay in every denominator"}


def build_emergency_service(ctx: DatasetContext, graph: RoutingGraph, engine: RoutingEngine) -> EmergencyServiceImpl:
    return EmergencyServiceImpl(ctx, graph, engine)
