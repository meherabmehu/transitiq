"""Paired baseline-vs-TransitIQ comparisons in the digital twin (simulation only).

A comparison runs **two independent engines** (``scripts/generation/queue_model_v2.py``,
V2.1 configuration, unmodified) that share everything except the route choice of the
adopting share of the demand:

* identical initial state: one canonical warm-up from 00:00 (empty network) to the start of
  the strategy window, deep-copied into both sides (shared snapshot);
* identical Poisson demand draws (drawn once per job, same stream as the live twin and the
  harness: ``SeedSequence(seed).spawn(6)[5]``), identical scenario incident schedule, rain,
  signal plans (the engine's fixed-time plans), timestamps, evaluation window, drain-down and
  unfinished-trip accounting;
* independent assignment: each side has its own strategy (``canonical`` = the engine's logit +
  habitual choice for everybody, or A-F from ``app.intelligence`` for the adopting share
  ``adoption`` of every OD's demand; non-adopters keep the canonical choice).

Execution is ``lockstep_paired``: both engines are advanced alternately, interval by
interval, in one worker thread, so playback frames of both sides are aligned by interval as
soon as they exist. Nothing runs in parallel (the label says so in the API).

Protocol and metrics follow ``experiments/phase2b/core.py`` (read-only reference):

* strategies see the lagged edge travel times of the previous interval; C/E/F use the online
  predictor (same-slot historical profile of the V2.1 weekday train days corrected by the
  current/historical ratio, phi = 0.8); ``prediction_sigma`` injects multiplicative error;
* observation layer (true state unchanged): ``delay_intervals`` (stale observations, S13),
  ``sensor_missing_rate`` (failed sensors fall back to the historical profile, S12);
* TSTT (veh.h) = vehicle-hours in the network and waiting at origins from the evaluation
  start to the end of the drain-down + the remaining free-flow time of unfinished trips;
  mean / P95 trip time from time-dependent traversal of the departing cohorts; overloaded
  road-hours = non-connector edges with v/c > 0.9 or queue > 50 % of storage.

Differences from the experiments' route set (documented): adopters are assigned over the
**legal canonical candidate paths** (paths with a prohibited movement removed); the 251
penalty alternatives of ``alternative_paths.parquet`` used by the experiments are not added
(the live engine's path set must stay the canonical one). Results are therefore comparable
in method, not identical in value, to ``experiments/phase2b/results``.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError
from app.core.timeutils import now_dhaka
from app.domains.base import DomainInfo, ServiceStatus
from app.realtime.events import Channel, EventEnvelope
from app.realtime.publish import Publisher
from app.services import simulation as sim

logger = logging.getLogger("transitiq.twin")

REPO_ROOT = sim.REPO_ROOT
IPD = sim.IPD
STEP_S = 300.0
STRATEGY_IDS = ("A", "B", "C", "D", "E", "F")
SideStrategy = Literal["canonical", "A", "B", "C", "D", "E", "F"]
REPORT_EPS = 0.15

INFO = DomainInfo(
    name="twin_comparison",
    title="Digital-twin paired strategy comparison",
    dependency="requires the simulation network setup and app.intelligence strategies",
    features=("F10", "F12", "F21"),
    challenges=("C3",),
)


# ---- route set (legal canonical candidate paths) -------------------------------------------
@dataclass
class RouteSet:
    legal: np.ndarray       # (P,) bool over the canonical path set
    legal_idx: np.ndarray   # indices of legal paths
    seg_route: np.ndarray   # flattened legal routes (route = position in legal_idx)
    seg_edge: np.ndarray
    route_od: np.ndarray
    n_od: int
    path_len_m: np.ndarray  # (P,)
    path_tff: np.ndarray    # (P,)


_ROUTES: dict[int, RouteSet] = {}
_ROUTES_LOCK = threading.Lock()


def _prohibited_pairs(net: Any, datasets: Path) -> set[tuple[int, int]]:
    import pandas as pd

    idx = {str(r): i for i, r in enumerate(net.road_id)}
    bad: set[tuple[int, int]] = set()
    mv_path = datasets / "derived" / "intersection_movements.parquet"
    if mv_path.is_file():
        mv = pd.read_parquet(mv_path, columns=["from_road_id", "to_road_id", "is_valid_movement"])
        bad |= {(idx[a], idx[b]) for a, b, ok in zip(mv["from_road_id"], mv["to_road_id"],
                                                     mv["is_valid_movement"])
                if not ok and a in idx and b in idx}
    tr_path = datasets / "supplementary" / "turn_restrictions.parquet"
    if tr_path.is_file():
        tr = pd.read_parquet(tr_path)
        tr = tr[(tr["mapping_status"] == "mapped_sim_network")
                & tr["restriction_type"].astype(str).str.startswith("no_")]
        bad |= {(idx[a], idx[b]) for a, b in zip(tr["from_edge"], tr["to_edge"])
                if a in idx and b in idx}
    return bad


def route_set(net: Any, paths: Any, datasets: Path | None = None) -> RouteSet:
    """Legal routes over the canonical path set (cached per path set object)."""
    key = id(paths)
    with _ROUTES_LOCK:
        if key in _ROUTES:
            return _ROUTES[key]
        bad = _prohibited_pairs(net, datasets or REPO_ROOT / "datasets")
        pe = [np.asarray(e, np.int64) for e in paths.path_edges]

        def legal_path(e: np.ndarray) -> bool:
            if any(net.target[a] != net.source[b] for a, b in zip(e[:-1], e[1:])):
                return False
            return not any((int(a), int(b)) in bad for a, b in zip(e[:-1], e[1:]))

        legal = np.array([legal_path(e) for e in pe])
        li = np.nonzero(legal)[0]
        sr = np.concatenate([np.full(len(pe[p]), k, np.int64) for k, p in enumerate(li)])
        se = np.concatenate([pe[p] for p in li]).astype(np.int64)
        rs = RouteSet(legal, li, sr, se, np.asarray(paths.path_od)[li].astype(np.int64),
                      int(paths.n_od), np.array([net.length_m[e].sum() for e in pe]),
                      np.asarray(paths.path_tff, float))
        _ROUTES.clear()  # bounded: one path set per process
        _ROUTES[key] = rs
        return rs


# ---- historical profile and predictor -------------------------------------------------------
_HIST: dict[str, np.ndarray] = {}
_HIST_LOCK = threading.Lock()


def historical_profile(net: Any, traffic_path: Path, cache_dir: Path) -> np.ndarray:
    """(288, N) same-slot mean true travel time (s) of the V2.1 weekday train days
    (1-21 Sept 2026, up to 21 Sept 23:25 as in the experiments), streamed one row group (day)
    at a time to bound memory. Cached as ``.npy`` (no pickle) under ``cache_dir``."""
    key = str(traffic_path)
    with _HIST_LOCK:
        if key in _HIST:
            return _HIST[key]
        cache = Path(cache_dir) / "hist_profile_v2_1_weekday_train.npy"
        n = int(net.n_edges)
        if cache.is_file():
            prof = np.load(cache, allow_pickle=False)
            if prof.shape == (IPD, n):
                _HIST.clear()
                _HIST[key] = prof
                return prof
        if not traffic_path.is_file():
            raise AppError(503, "DATASET_UNAVAILABLE", "Predictive strategies (C, E, F) need the "
                           "local historical traffic table.", {"dataset": "historical_traffic"})
        import pandas as pd
        import pyarrow.parquet as pq

        idx = {str(r): i for i, r in enumerate(net.road_id)}
        sums = np.zeros((IPD, n))
        counts = np.zeros((IPD, n))
        cutoff = pd.Timestamp("2026-09-21 23:25", tz="Asia/Dhaka")
        pf = pq.ParquetFile(traffic_path)
        for g in range(pf.metadata.num_row_groups):
            t = pf.read_row_group(g, columns=["timestamp", "road_id", "true_travel_time_sec",
                                              "is_weekend"]).to_pandas()
            t = t[(t["timestamp"] <= cutoff) & ~t["is_weekend"].astype(bool)]
            if t.empty:
                continue
            e = t["road_id"].map(idx)
            ok = e.notna().to_numpy()
            ts = t["timestamp"].dt.tz_convert("Asia/Dhaka")
            slot = (ts.dt.hour * 12 + ts.dt.minute // 5).to_numpy()[ok]
            ei = e.to_numpy()[ok].astype(int)
            np.add.at(sums, (slot, ei), t["true_travel_time_sec"].to_numpy(float)[ok])
            np.add.at(counts, (slot, ei), 1.0)
        prof = np.tile(np.asarray(net.tff_s, float), (IPD, 1))
        has = counts > 0
        prof[has] = sums[has] / counts[has]
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(cache.stem + ".tmp.npy")
        np.save(tmp, prof)
        tmp.replace(cache)
        _HIST.clear()
        _HIST[key] = prof
        return prof


class Predictor:
    """pred(t) = mean_h=1,2 hist[s+h] * (1 + (obs/hist[s] - 1) * phi**h), floored at free flow
    (``experiments/phase2b/core.py::Predictor``)."""

    def __init__(self, hist: np.ndarray, tff: np.ndarray, phi: float = 0.8) -> None:
        self.hist, self.tff, self.phi = hist, np.asarray(tff, float), phi

    def __call__(self, slot_obs: int, obs: np.ndarray) -> np.ndarray:
        h0 = np.maximum(self.hist[slot_obs % IPD], 1e-6)
        ratio = obs / h0 - 1.0
        out = np.zeros_like(obs)
        for h in (1, 2):
            out += self.hist[(slot_obs + h) % IPD] * (1 + ratio * self.phi ** h)
        return np.maximum(out / 2, self.tff)


# ---- observation layer ----------------------------------------------------------------------
class ObservationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delay_intervals: int = Field(default=0, ge=0, le=6,
                                 description="strategies see observations this many intervals older")
    sensor_missing_rate: float = Field(default=0.0, ge=0, le=0.9,
                                       description="share of roads whose sensor failed (fixed set)")
    prediction_sigma: float = Field(default=0.0, ge=0, le=1.0,
                                    description="multiplicative forecast error (C/E/F)")


@dataclass
class PolicyContext:
    routes: RouteSet
    predictor: Predictor | None
    hist: np.ndarray | None
    observation: ObservationSettings
    failed_sensors: np.ndarray  # (N,) bool


def failed_sensor_mask(n_edges: int, rate: float, seed: int) -> np.ndarray:
    """Deterministic set of failed sensors (same on both sides of a comparison)."""
    if rate <= 0:
        return np.zeros(n_edges, bool)
    rng = np.random.default_rng([int(seed), 2026, 12])
    return rng.random(n_edges) < rate


# ---- policy engine ----------------------------------------------------------------------------
def _engine_base() -> type:
    sim.ensure_engine_importable()
    from scripts.generation.queue_model_v2 import QueueModelV2

    return QueueModelV2


def make_policy_engine(base_cls: type | None = None) -> type:
    """QueueModelV2 subclass whose ``split_demand`` routes the adopted share with a strategy.

    With no policy (or adoption 0, or before ``active_from``) it calls the parent unchanged,
    so the canonical engine is reproduced exactly."""
    base = base_cls or _engine_base()

    class PolicyEngine(base):  # type: ignore[misc, valid-type]
        policy: dict[str, Any] | None = None
        context: PolicyContext | None = None
        active_from: int = 0
        cap_mult_now: Any = 1.0

        def configure(self, policy: dict[str, Any] | None, context: PolicyContext | None,
                      seed: int, active_from: int = 0) -> None:
            self.policy, self.context, self.active_from = policy, context, int(active_from)
            self.t_int = getattr(self, "t_int", 0)
            self.obs_hist: deque[np.ndarray] = getattr(self, "obs_hist", deque(maxlen=8))
            self.flow_hist: deque[np.ndarray] = getattr(self, "flow_hist", deque(maxlen=8))
            self.ad_edge_vph = np.zeros(self.N)
            sigma = float(context.observation.prediction_sigma) if context else 0.0
            self.noise_rng = np.random.default_rng([int(seed), 2026, int(round(sigma * 1000))])
            self.stats = {"adopted_veh": 0.0, "fallback_veh": 0.0, "unserved_adopters": 0.0}

        def _adoption(self, t: int) -> float:
            p = self.policy
            if not p or not p.get("strategy") or t < self.active_from:
                return 0.0
            value = p.get("adoption")
            if value is None:  # live twin: ``engine.adoption`` set from the start request
                value = getattr(self, "adoption", None)
            return float(value or 0.0)

        def split_demand(self, od_trips, edge_tt, closed):
            if not hasattr(self, "t_int"):
                self.configure(self.policy, self.context, 0, self.active_from)
            t = self.t_int
            self.t_int += 1
            self.obs_hist.append(np.asarray(edge_tt, float).copy())
            self.flow_hist.append(np.asarray(self.last_inflow_vph, float).copy())
            alpha = self._adoption(t)
            if alpha <= 0 or self.context is None:
                self.ad_edge_vph = np.zeros(self.N)
                return super().split_demand(od_trips, edge_tt, closed)
            from app.intelligence import EdgeCostModel, Strategy, assign_many

            ctx = self.context
            R = ctx.routes
            s = Strategy(self.policy["strategy"])
            # non-adopters: canonical logit + habitual split (also re-splits stranded vehicles)
            pt = super().split_demand((1.0 - alpha) * od_trips, edge_tt, closed)
            dem_ad = alpha * np.asarray(od_trips, float)
            self.counters.generated += float(dem_ad.sum())
            d = int(ctx.observation.delay_intervals)
            obs = self.obs_hist[max(0, len(self.obs_hist) - 1 - d)].copy()
            flow_tot = self.flow_hist[max(0, len(self.flow_hist) - 1 - d)]
            slot_obs = t - 1 - d
            if ctx.failed_sensors.any():
                fill = ctx.hist[slot_obs % IPD] if ctx.hist is not None else self.net.tff_s
                obs[ctx.failed_sensors] = fill[ctx.failed_sensors]
            tff = np.asarray(self.net.tff_s, float)
            cm = EdgeCostModel(tff, self.base_cap * self.cap_mult_now, self.net.length_m,
                               closed=closed)
            pred = None
            z = self.noise_rng.standard_normal(self.N)
            if s.predictive:
                if ctx.predictor is None:
                    raise AppError(503, "DATASET_UNAVAILABLE", "No predictor for strategy "
                                   f"{s.value}.")
                pred = ctx.predictor(slot_obs, obs)
                sig = float(ctx.observation.prediction_sigma)
                if sig > 0:
                    pred = np.maximum(pred * np.maximum(0.1, 1 + sig * z), tff)
            bg = np.maximum(0.0, flow_tot - self.ad_edge_vph)
            if s.coordinated:
                def strip(x: np.ndarray) -> np.ndarray:
                    inc = cm.loaded_time(np.where(closed, np.inf, x), bg,
                                         np.maximum(0.0, flow_tot - bg)) - x
                    return np.where(closed, np.inf,
                                    np.maximum(tff, x - np.where(np.isfinite(inc), inc, 0.0)))
                cur_in, pred_in = strip(obs), (None if pred is None else strip(pred))
            else:
                cur_in = np.where(closed, np.inf, obs)
                pred_in = None if pred is None else np.where(closed, np.inf, pred)
            res = assign_many(s, R.seg_route, R.seg_edge, R.route_od, R.n_od, dem_ad, cur_in,
                              pred_in, bg, cm, epsilon=float(self.policy.get("epsilon",
                                                                             REPORT_EPS)),
                              n_chunks=int(self.policy.get("n_chunks", 10)),
                              interval_s=float(self.interval_s))
            lost = float(dem_ad[~res.served].sum())
            self.counters.unserved += lost
            pt = np.asarray(pt, float).copy()
            pt[R.legal_idx] += res.flow_veh
            self.ad_edge_vph = res.edge_added_vph
            self.stats["adopted_veh"] += float(dem_ad[res.served].sum())
            self.stats["fallback_veh"] += float(dem_ad[res.fallback].sum())
            self.stats["unserved_adopters"] += lost
            return pt

    PolicyEngine.__name__ = f"Policy{base.__name__}"
    return PolicyEngine


# ---- live-twin strategy factories (SimulationService hook) ------------------------------------
def policy_factories(datasets: Path | None = None,
                     traffic_path: Path | None = None,
                     cache_dir: Path | None = None) -> dict[str, Any]:
    """``{"A": factory, ..., "F": factory}`` for ``build_simulation_service(strategies=...)``.

    The live twin sets ``engine.adoption`` from the start request; the policy is active from
    the first interval. Predictive strategies need the local historical traffic table."""
    def factory_for(code: str):
        def factory(base_cls: type) -> type:
            Engine = make_policy_engine(base_cls)

            class LivePolicy(Engine):  # type: ignore[misc, valid-type]
                def __init__(self, net, paths, cfg):
                    super().__init__(net, paths, cfg)
                    routes = route_set(net, paths, datasets)
                    hist = pred = None
                    if code in ("C", "E", "F"):
                        hist = historical_profile(net, traffic_path or default_traffic_path(),
                                                  cache_dir or default_cache_dir())
                        pred = Predictor(hist, net.tff_s)
                    ctx = PolicyContext(routes, pred, hist, ObservationSettings(),
                                        np.zeros(int(net.n_edges), bool))
                    self.configure({"strategy": code, "adoption": None}, ctx, 0, 0)

            LivePolicy.__name__ = f"LivePolicy{code}"
            return LivePolicy
        return factory
    return {code: factory_for(code) for code in STRATEGY_IDS}


def default_traffic_path() -> Path:
    return REPO_ROOT / "datasets" / "synthetic" / "v2_1" / "historical_traffic.parquet"


def default_cache_dir() -> Path:
    return sim.BACKEND_DIR / "var" / "cache"


# ---- requests and results -------------------------------------------------------------------
class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    demand_multiplier: float = Field(default=1.0, gt=0, le=2.0)
    baseline_strategy: SideStrategy = "B"
    treatment_strategy: SideStrategy = "F"
    adoption: float = Field(default=0.5, ge=0, le=1, description="adopting share of every OD's "
                            "demand on each strategy side (canonical sides ignore it)")
    epsilon: float = Field(default=0.15, ge=0, le=1, description="fairness cap of strategy F")
    eval_start: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
                                   description="HH:MM (default: scenario start time)")
    eval_minutes: int | None = Field(default=None, ge=5, le=480,
                                     description="default: scenario duration, at least 60")
    drain_minutes: int = Field(default=60, ge=0, le=180,
                               description="no new demand; unfinished trips counted at the end")
    strategy_warmup_minutes: int = Field(default=60, ge=0, le=180,
                                         description="strategies active before the evaluation")
    observation: ObservationSettings | None = None
    apply_scenario_observation: bool = Field(
        default=True, description="S12 -> sensor_missing_rate 0.2 (SF03), S13 -> delay 1 (SF14) "
        "when 'observation' is not given")
    include_live_incidents: bool = Field(
        default=False, description="apply the operator incidents active at creation for the "
        "whole run (frozen, so the comparison stays reproducible)")


class EmergencyProbeRequest(BaseModel):
    """E1 (normal routing) vs E2 (emergency-aware routing) passive probes on one simulated
    trajectory. Either ``request_id`` (``datasets/supplementary/emergency_requests.parquet``)
    or origin / destination node, time and vehicle type."""

    model_config = ConfigDict(extra="forbid")

    request_id: str | None = Field(default=None, pattern=r"^ER\d{5}$")
    scenario_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,64}$",
                                    description="traffic scenario (default: the request's)")
    origin_node: int | None = Field(default=None, ge=0)
    destination_node: int | None = Field(default=None, ge=0)
    request_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    vehicle_type: Literal["ambulance", "fire_service", "rescue_vehicle"] = "ambulance"
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    demand_multiplier: float = Field(default=1.0, gt=0, le=2.0)


BRANCH_BEFORE, BRANCH_LEN = 6, 18  # branch: 30 min before the request, 90 min long


@dataclass
class Window:
    t_active: int
    t_eval: int
    t_demand_end: int
    t_end: int

    @property
    def n(self) -> int:
        return self.t_end - self.t_active


@dataclass
class _Job:
    comparison_id: str
    request: Any  # ComparisonRequest | EmergencyProbeRequest
    actor: str
    created_at: str
    state: str = "queued"     # queued | running | completed | failed | cancelled
    progress: float = 0.0
    interval: int | None = None
    window: Window | None = None
    observation: ObservationSettings | None = None
    live_frozen: dict[str, dict] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None
    cancel: bool = False
    started: float | None = None
    finished: float | None = None
    rerun_of: str | None = None
    kind: str = "comparison"   # comparison | emergency_probe
    emergency: dict[str, Any] | None = None


def wq(v: np.ndarray, w: np.ndarray, q: float) -> float | None:
    m = (w > 0) & np.isfinite(v)
    if not m.any():
        return None
    o = np.argsort(v[m])
    cw = np.cumsum(w[m][o]) / w[m].sum()
    return float(v[m][o][min(np.searchsorted(cw, q), len(o) - 1)])


def traverse(TT: np.ndarray, path_edges: list[np.ndarray], t_dep: np.ndarray, t0: int) -> np.ndarray:
    """Time-dependent traversal time (s) of every path for departures at the start of the
    intervals ``t_dep`` (``TT[k]`` = edge times of interval ``t0 + k``, clamped at the end)."""
    P = len(path_edges)
    L = max(len(e) for e in path_edges)
    E = np.full((P, L), -1, np.int64)
    for p, e in enumerate(path_edges):
        E[p, :len(e)] = e
    out = np.zeros((len(t_dep), P))
    for j, td in enumerate(t_dep):
        clock = np.full(P, (td - t0) * STEP_S)
        for k in range(L):
            e = E[:, k]
            m = e >= 0
            ki = np.clip((clock // STEP_S).astype(int), 0, len(TT) - 1)
            clock = np.where(m, clock + TT[ki, np.maximum(e, 0)], clock)
        out[j] = clock - (td - t0) * STEP_S
    return out


class _Side:
    """Per-interval records of one side (bounded by the job window)."""

    def __init__(self, name: str, strategy: str, model: Any, n: int, N: int, P: int) -> None:
        self.name, self.strategy, self.model = name, strategy, model
        self.TT = np.zeros((n, N), np.float32)
        self.PT = np.zeros((n, P), np.float32)
        self.speed = np.zeros((n, N), np.float32)
        self.queue = np.zeros((n, N), np.float32)
        self.flow = np.zeros((n, N), np.float32)
        self.over = np.zeros((n, N), bool)
        self.vc = np.zeros((n, N), np.float32)
        self.VH = np.zeros(n)
        self.rows: list[dict[str, Any]] = []
        self.resid = 0.0
        self.c_start: dict[str, float] | None = None


def _counters(model: Any) -> dict[str, float]:
    c = model.counters
    return {k: float(v) for k, v in (c.items() if isinstance(c, dict) else c.__dict__.items())}


KPI_KEYS = ("TSTT_veh_h", "mean_tt_min", "p95_tt_min", "completed_trips", "unfinished_trips",
            "max_queue_veh", "overloaded_road_h", "generated_trips", "unserved_trips",
            "diverted_closure_trips", "unfinished_penalty_veh_h", "mean_total_queue_veh",
            "max_vc")


class TwinComparisonService:
    """Bounded job queue (one worker thread) of paired comparisons; results under
    ``backend/var/runs/comparisons`` (keep the newest ``keep_results``)."""

    info = INFO
    implementation = "lockstep-paired-queue-model-v2"
    EXECUTION = "lockstep_paired"
    EXECUTION_NOTE = ("Two independent engines advanced alternately, interval by interval, in "
                      "one worker thread (deterministic, not parallel); frames of both sides "
                      "are aligned by interval.")

    def __init__(self, ctx: Any, simulation: sim.SimulationServiceImpl | None = None,
                 event_bus: Any = None, incident_service: Any = None,
                 runs_dir: Path | None = None, max_queue: int = 4, keep_results: int = 20,
                 keep_frames_in_memory: int = 3, cfg: dict | None = None,
                 setup_provider: Any = None, traffic_path: Path | None = None,
                 cache_dir: Path | None = None) -> None:
        self.ctx = ctx
        self.simulation = simulation
        self.incident_service = incident_service
        self.publisher = Publisher(event_bus)
        self.catalog = (simulation.catalog if simulation is not None
                        else sim.ScenarioCatalog(Path(ctx.scenarios_dir)))
        base_runs = Path(runs_dir) if runs_dir else (
            Path(simulation.settings.sim_runs_dir) if simulation is not None
            else sim.SimulationSettings().sim_runs_dir)
        self.dir = base_runs / "comparisons"
        self.max_queue = int(max_queue)
        self.keep_results = int(keep_results)
        self.keep_frames = int(keep_frames_in_memory)
        self._cfg = cfg
        self._setup_provider = setup_provider or (simulation._setup_provider if simulation
                                                  else sim.get_setup)
        self.traffic_path = traffic_path or default_traffic_path()
        self.cache_dir = cache_dir or default_cache_dir()
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._jobs: OrderedDict[str, _Job] = OrderedDict()
        self._queue: deque[str] = deque()
        self._frames: OrderedDict[str, dict[str, np.ndarray]] = OrderedDict()
        self._worker: threading.Thread | None = None
        self._shutdown = False

    # ---- infrastructure ---------------------------------------------------------------------
    @property
    def cfg(self) -> dict:
        if self._cfg is None:
            self._cfg = (self.simulation.cfg if self.simulation is not None
                         else sim.load_engine_config(getattr(self.ctx, "version", "v2.1")))
        return self._cfg

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    def close(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._shutdown = True
            for job in self._jobs.values():
                if job.state in ("queued", "running"):
                    job.cancel = True
            self._wake.notify_all()
            worker = self._worker
        if worker is not None:
            worker.join(timeout)

    # ---- API ----------------------------------------------------------------------------------
    def create(self, request: ComparisonRequest, actor: Any, rerun_of: str | None = None
               ) -> dict[str, Any]:
        name = getattr(actor, "name", None) or str(actor)
        self.catalog.get(request.scenario_id)  # 404 early
        if request.baseline_strategy == request.treatment_strategy and request.baseline_strategy \
                == "canonical":
            raise AppError(422, "VALIDATION_ERROR", "Both sides are canonical; nothing to compare.")
        window = self._window(request)
        observation = self._observation(request)
        live: dict[str, dict] = {}
        if request.include_live_incidents and self.incident_service is not None:
            live = copy.deepcopy(self.incident_service.active_effects() or {})
        self.publisher.capture_loop()
        with self._lock:
            pending = sum(1 for j in self._jobs.values() if j.state in ("queued", "running"))
            if pending >= self.max_queue:
                raise AppError(429, "QUEUE_FULL", "The comparison queue is full; retry later.",
                               {"max_queue": self.max_queue})
            cid = "cmp_" + now_dhaka().strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:6]
            job = _Job(cid, request, name, now_dhaka().isoformat(), window=window,
                       observation=observation, live_frozen=live, rerun_of=rerun_of)
            self._jobs[cid] = job
            self._queue.append(cid)
            self._trim_jobs()
            self._ensure_worker()
            self._wake.notify_all()
            return self._summary(job)

    def create_emergency(self, request: EmergencyProbeRequest, actor: Any) -> dict[str, Any]:
        """Queue E1 / E2 passive emergency probes on one trajectory of the twin."""
        name = getattr(actor, "name", None) or str(actor)
        spec = self._emergency_spec(request)
        self.catalog.get(spec["scenario_id"])
        self.publisher.capture_loop()
        with self._lock:
            pending = sum(1 for j in self._jobs.values() if j.state in ("queued", "running"))
            if pending >= self.max_queue:
                raise AppError(429, "QUEUE_FULL", "The comparison queue is full; retry later.",
                               {"max_queue": self.max_queue})
            cid = "cmp_" + now_dhaka().strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:6]
            job = _Job(cid, request, name, now_dhaka().isoformat(), kind="emergency_probe",
                       emergency=spec, observation=ObservationSettings())
            self._jobs[cid] = job
            self._queue.append(cid)
            self._trim_jobs()
            self._ensure_worker()
            self._wake.notify_all()
            return self._summary(job)

    def _emergency_spec(self, req: EmergencyProbeRequest) -> dict[str, Any]:
        import pandas as pd

        spec: dict[str, Any] = {"vehicle_type": req.vehicle_type, "context": {}}
        if req.request_id:
            path = REPO_ROOT / "datasets" / "supplementary" / "emergency_requests.parquet"
            if not path.is_file():
                raise AppError(503, "DATASET_UNAVAILABLE", "emergency_requests is missing.")
            df = pd.read_parquet(path)
            row = df[df["request_id"] == req.request_id]
            if row.empty:
                raise AppError(404, "NOT_FOUND", "Unknown emergency request.",
                               {"request_id": req.request_id})
            r = row.iloc[0]
            ts = pd.Timestamp(r["request_timestamp"]).tz_convert("Asia/Dhaka")
            spec.update({"request_id": req.request_id, "origin_node": int(r["origin_node"]),
                         "destination_node": int(r["destination_node"]),
                         "destination_facility_id": r["destination_facility_id"],
                         "second_of_day": ts.hour * 3600 + ts.minute * 60 + ts.second,
                         "vehicle_type": str(r["vehicle_type"]),
                         "scenario_id": req.scenario_id or str(r["scenario_id"]),
                         "context": json.loads(r["incident_context"] or "{}"),
                         "dataset_reachability": r["network_reachability"]})
        else:
            if req.origin_node is None or req.destination_node is None or not req.request_time:
                raise AppError(422, "VALIDATION_ERROR", "Give request_id, or origin_node, "
                               "destination_node and request_time.")
            h, m = (int(x) for x in req.request_time.split(":"))
            spec.update({"origin_node": req.origin_node, "destination_node": req.destination_node,
                         "second_of_day": h * 3600 + m * 60,
                         "scenario_id": req.scenario_id or "S16"})
        return spec

    def rerun(self, comparison_id: str, actor: Any) -> dict[str, Any]:
        """Deterministic reset: a new comparison with the same request (same seed and inputs;
        frozen live incidents are re-read only if the original included them)."""
        job = self._get(comparison_id, allow_disk=True)
        kind = job.kind if isinstance(job, _Job) else job.get("kind", "comparison")
        raw = job.request if isinstance(job, _Job) else job["request"]
        if kind == "emergency_probe":
            request = raw if isinstance(raw, EmergencyProbeRequest) else EmergencyProbeRequest(**raw)
            out = self.create_emergency(request, actor)
            with self._lock:
                self._jobs[out["comparison_id"]].rerun_of = comparison_id
            return {**out, "rerun_of": comparison_id}
        request = raw if isinstance(raw, ComparisonRequest) else ComparisonRequest(**raw)
        return self.create(request, actor, rerun_of=comparison_id)

    def cancel(self, comparison_id: str, actor: Any) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(comparison_id)
            if job is None:
                raise AppError(404, "NOT_FOUND", "Unknown comparison.",
                               {"comparison_id": comparison_id})
            if job.state not in ("queued", "running"):
                raise AppError(409, "CONFLICT", f"The comparison is {job.state}.")
            job.cancel = True
            if job.state == "queued":
                job.state = "cancelled"
                if comparison_id in self._queue:
                    self._queue.remove(comparison_id)
            self._wake.notify_all()
            return self._summary(job)

    def get(self, comparison_id: str) -> dict[str, Any]:
        job = self._get(comparison_id, allow_disk=True)
        if isinstance(job, _Job):
            with self._lock:
                return self._summary(job, full=True)
        return job

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            out = [self._summary(j) for j in reversed(self._jobs.values())]
        seen = {o["comparison_id"] for o in out}
        if self.dir.is_dir():
            for p in sorted(self.dir.glob("cmp_*.json"), key=lambda f: f.stat().st_mtime,
                            reverse=True):
                cid = p.stem
                if cid in seen:
                    continue
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                out.append({k: data.get(k) for k in ("comparison_id", "state", "scenario_id",
                                                     "execution", "created_at", "request")})
        return out[:limit]

    def frames(self, comparison_id: str, from_interval: int | None = None, limit: int = 12
               ) -> dict[str, Any]:
        """Synchronized playback: per interval both sides' per-edge speed / queue / flow and
        the deltas (treatment - baseline), plus per-side KPIs of that interval."""
        job = self._get(comparison_id, allow_disk=True)
        arrays = self._frames.get(comparison_id)
        if arrays is None:
            arrays = self._load_frames(comparison_id)
        if arrays is None:
            raise AppError(409, "CONFLICT", "No frames available yet for this comparison.")
        t_active = int(arrays["t_active"][0])
        done = int(arrays["done"][0])
        start = t_active if from_interval is None else int(from_interval)
        if start < t_active:
            start = t_active
        limit = max(1, min(int(limit), 48))
        stop = min(t_active + done, start + limit)
        road_ids = self._road_ids()
        out = []
        for t in range(start, stop):
            k = t - t_active
            b = {"speed_kph": arrays["b_speed"][k], "queue_veh": arrays["b_queue"][k],
                 "flow_vph": arrays["b_flow"][k]}
            tr = {"speed_kph": arrays["t_speed"][k], "queue_veh": arrays["t_queue"][k],
                  "flow_vph": arrays["t_flow"][k]}
            out.append({
                "interval": t, "sim_time": _sim_time_iso(t, bool(arrays["weekend"][0])),
                "baseline": {k2: np.round(v, 2).tolist() for k2, v in b.items()}
                | {"veh_h": float(arrays["b_vh"][k])},
                "treatment": {k2: np.round(v, 2).tolist() for k2, v in tr.items()}
                | {"veh_h": float(arrays["t_vh"][k])},
                "delta": {k2: np.round(tr[k2] - b[k2], 2).tolist() for k2 in b}
                | {"veh_h": float(arrays["t_vh"][k] - arrays["b_vh"][k])},
            })
        state = job.state if isinstance(job, _Job) else job.get("state")
        return {"comparison_id": comparison_id, "simulated": True, "execution": self.EXECUTION,
                "state": state, "road_ids": road_ids, "first_interval": t_active,
                "available_intervals": done, "from_interval": start, "frames": out,
                "next_interval": stop if stop < t_active + done else None}

    def timeseries(self, comparison_id: str) -> dict[str, Any]:
        data = self.get(comparison_id)
        result = data.get("result") or {}
        if not result:
            raise AppError(409, "CONFLICT", "The comparison has no results yet.")
        return {"comparison_id": comparison_id, "simulated": True,
                "timeseries": result.get("timeseries", [])}

    # ---- internals ----------------------------------------------------------------------------
    def _road_ids(self) -> list[str]:
        try:
            setup = self._setup_provider(self.cfg)
            return [str(r) for r in setup.net.road_id]
        except Exception:  # noqa: BLE001
            return list(getattr(self.ctx, "road_ids", []))

    def _get(self, comparison_id: str, allow_disk: bool = False) -> _Job | dict[str, Any]:
        with self._lock:
            job = self._jobs.get(comparison_id)
        if job is not None:
            return job
        if allow_disk:
            path = self.dir / f"{comparison_id}.json"
            if comparison_id.replace("_", "").isalnum() and path.is_file():
                return json.loads(path.read_text(encoding="utf-8"))
        raise AppError(404, "NOT_FOUND", "Unknown comparison.", {"comparison_id": comparison_id})

    def _trim_jobs(self) -> None:
        """Bounded in-memory registry: finished jobs beyond ``keep_results`` are dropped (their
        results stay on disk under the same retention)."""
        finished = [cid for cid, j in self._jobs.items()
                    if j.state in ("completed", "failed", "cancelled")]
        while len(self._jobs) > self.keep_results and finished:
            self._jobs.pop(finished.pop(0), None)

    def _window(self, req: ComparisonRequest) -> Window:
        scen = self.catalog.get(req.scenario_id)
        t_eval = sim._interval_of(req.eval_start or scen.get("start_time") or "08:00")
        minutes = req.eval_minutes or max(60, int(scen.get("duration_minutes") or 60))
        t_active = max(1, t_eval - req.strategy_warmup_minutes // 5)
        t_demand_end = min(IPD, t_eval + max(1, minutes // 5))
        t_end = min(IPD, t_demand_end + req.drain_minutes // 5)
        if t_eval >= t_end or t_active > t_eval:
            raise AppError(422, "VALIDATION_ERROR", "Empty evaluation window.")
        return Window(t_active, t_eval, t_demand_end, t_end)

    def _observation(self, req: ComparisonRequest) -> ObservationSettings:
        if req.observation is not None:
            return req.observation
        if req.apply_scenario_observation:
            scen = self.catalog.get(req.scenario_id)
            prof = (scen.get("incident_configuration") or {}).get("sensor_profile")
            if prof:
                p = self._sensor_profile(prof)
                if p.get("type") == "random_missing":
                    return ObservationSettings(sensor_missing_rate=float(p["missing_rate"]))
                if p.get("type") == "delayed_readings":
                    return ObservationSettings(delay_intervals=int(p["delay_intervals"]))
        return ObservationSettings()

    def _sensor_profile(self, pid: str) -> dict[str, Any]:
        path = Path(self.ctx.scenarios_dir) / "sensor_failure_profiles.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for p in data["profiles"]:
            if p["profile_id"] == pid:
                return p
        return {}

    def _summary(self, job: _Job, full: bool = False) -> dict[str, Any]:
        w = job.window
        out: dict[str, Any] = {
            "comparison_id": job.comparison_id, "state": job.state, "simulated": True,
            "execution": self.EXECUTION, "execution_note": self.EXECUTION_NOTE,
            "kind": job.kind,
            "scenario_id": (job.emergency or {}).get("scenario_id", job.request.scenario_id)
            if job.kind == "emergency_probe" else job.request.scenario_id,
            "created_at": job.created_at,
            "actor": job.actor, "progress": round(job.progress, 4), "interval": job.interval,
            "request": job.request.model_dump(mode="json"),
            "observation": job.observation.model_dump(mode="json") if job.observation else None,
            "window": None if w is None else {
                "strategies_active_from": w.t_active, "evaluation_start": w.t_eval,
                "demand_end": w.t_demand_end, "end": w.t_end,
                "evaluation_start_time": _hhmm(w.t_eval), "demand_end_time": _hhmm(w.t_demand_end),
                "end_time": _hhmm(w.t_end)},
            "live_incidents_frozen": sorted(job.live_frozen), "rerun_of": job.rerun_of,
            "error": job.error,
            "runtime_s": round((job.finished or time.monotonic()) - job.started, 2)
            if job.started else None,
        }
        if job.result is not None:
            out["kpis"] = job.result["kpis"]
            if full:
                out["result"] = job.result
        return out

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._shutdown = False
            self._worker = threading.Thread(target=self._loop, name="twin-compare", daemon=True)
            self._worker.start()

    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._shutdown and not self._queue:
                    self._wake.wait(1.0)
                if self._shutdown:
                    return
                job = self._jobs.get(self._queue.popleft())
                if job is None or job.state != "queued":
                    continue
                job.state = "running"
                job.started = time.monotonic()
            try:
                if job.kind == "emergency_probe":
                    self._run_emergency(job)
                else:
                    self._run(job)
            except Exception as exc:  # noqa: BLE001
                logger.exception("comparison failed", extra={"comparison_id": job.comparison_id})
                with self._lock:
                    job.state = "failed"
                    job.error = (exc.message if isinstance(exc, AppError)
                                 else f"{type(exc).__name__}: {exc}")[:500]
                    job.finished = time.monotonic()
                    self._persist(job)  # on disk before the state is visible
                self._emit("comparison.failed", {"comparison_id": job.comparison_id,
                                                 "error": job.error})

    def _policy_context(self, setup: Any, obs: ObservationSettings, seed: int,
                        needs_predictor: bool) -> PolicyContext:
        routes = route_set(setup.net, setup.paths)
        hist = pred = None
        if needs_predictor or obs.sensor_missing_rate > 0:
            try:
                hist = historical_profile(setup.net, self.traffic_path, self.cache_dir)
            except AppError:
                if needs_predictor:
                    raise
        if needs_predictor and hist is not None:
            pred = Predictor(hist, setup.net.tff_s)
        return PolicyContext(routes, pred, hist, obs,
                             failed_sensor_mask(int(setup.net.n_edges),
                                                obs.sensor_missing_rate, seed))

    def _run(self, job: _Job) -> None:
        req, w = job.request, job.window
        assert w is not None and job.observation is not None
        cfg = self.cfg
        setup = self._setup_provider(cfg)
        net = setup.net
        N, P = int(net.n_edges), len(setup.paths.path_od)
        index = {str(r): i for i, r in enumerate(net.road_id)}
        plan = self.catalog.plan(req.scenario_id, cfg, index)
        od = sim.od_model_for(cfg, setup, plan)
        scale = sim.interval_scale(cfg, plan, req.demand_multiplier)
        rng = np.random.default_rng(np.random.SeedSequence(req.seed).spawn(6)[5])
        D = np.zeros((w.t_end, len(od.od_pairs)))
        for t in range(w.t_end):  # same stream as the live twin up to the demand end
            D[t] = rng.poisson(sim.expected_demand(cfg, od, plan, scale, t)).astype(float)
        D[w.t_demand_end:] = 0.0
        sides = {"baseline": req.baseline_strategy, "treatment": req.treatment_strategy}
        needs_pred = any(s in ("C", "E", "F") for s in sides.values())
        pctx = self._policy_context(setup, job.observation, req.seed, needs_pred)
        Engine = make_policy_engine()
        conditions = [sim.interval_conditions(plan, N, t, job.live_frozen, index)
                      for t in range(w.t_end)]
        # shared warm-up (canonical) -> snapshot
        snap = Engine(net, setup.paths, cfg)
        snap.configure(None, None, req.seed, 0)
        for t in range(w.t_active):
            if job.cancel:
                return self._cancelled(job)
            cap, spd, closed, _ = conditions[t]
            snap.cap_mult_now = cap
            pt = snap.split_demand(D[t], snap.last_tt, closed)
            snap.run_interval(pt, cap, spd, closed)
            job.progress = 0.3 * (t + 1) / w.t_active
        run: dict[str, _Side] = {}
        for name, strat in sides.items():
            m = copy.deepcopy(snap)
            policy = None if strat == "canonical" else {
                "strategy": strat, "adoption": req.adoption, "epsilon": req.epsilon}
            m.configure(policy, pctx if policy else None, req.seed, w.t_active)
            run[name] = _Side(name, strat, m, w.n, N, P)
        del snap
        frames = {"t_active": np.array([w.t_active]), "done": np.array([0]),
                  "weekend": np.array([1 if plan.weekend else 0])}
        for k, t in enumerate(range(w.t_active, w.t_end)):
            if job.cancel:
                return self._cancelled(job)
            cap, spd, closed, _ = conditions[t]
            for side in run.values():
                self._step(side, k, t, w, D[t], cap, spd, closed)
            job.interval = t
            job.progress = 0.3 + 0.65 * (k + 1) / w.n
            if k % 6 == 5 or t == w.t_end - 1:
                self._emit("comparison.progress", {"comparison_id": job.comparison_id,
                                                   "interval": t, "progress": job.progress})
            self._publish_frames(job.comparison_id, run, k + 1, frames)
        result = self._results(job, run, w, setup)
        with self._lock:
            job.result = result
            job.state = "completed"
            job.progress = 1.0
            job.finished = time.monotonic()
            self._persist(job)  # on disk before the state is visible
        self._emit("comparison.completed", {"comparison_id": job.comparison_id,
                                            "kpis": result["kpis"]})

    def _publish_frames(self, cid: str, run: dict[str, _Side], done: int,
                        frames: dict[str, np.ndarray]) -> None:
        b, t = run["baseline"], run["treatment"]
        frames.update({"b_speed": b.speed, "b_queue": b.queue, "b_flow": b.flow, "b_vh": b.VH,
                       "t_speed": t.speed, "t_queue": t.queue, "t_flow": t.flow, "t_vh": t.VH,
                       "done": np.array([done])})
        with self._lock:
            self._frames[cid] = frames
            self._frames.move_to_end(cid)
            while len(self._frames) > self.keep_frames:  # bounded in-memory frames
                self._frames.popitem(last=False)

    def _step(self, side: _Side, k: int, t: int, w: Window, demand: np.ndarray,
              cap: np.ndarray, spd: np.ndarray, closed: np.ndarray) -> None:
        m = side.model
        if t == w.t_eval:
            side.c_start = _counters(m)
        m.cap_mult_now = cap
        pt = m.split_demand(demand, m.last_tt, closed)
        st = m.run_interval(pt, cap, spd, closed)
        c = st.counters
        resid = c["generated"] - (c["completed"] + c["diverted_closure"] + c["diverted_gridlock"]
                                  + c["unserved"] + c["waiting_at_origin"] + c["in_network"])
        side.resid = max(side.resid, abs(float(resid)))
        side.TT[k] = st.travel_time_s
        side.PT[k] = pt
        side.VH[k] = (st.mean_occupancy.sum() + c["waiting_at_origin"]) * STEP_S / 3600.0
        cap_e = np.maximum(st.capacity_vph, 1e-6)
        side.vc[k] = np.where(st.capacity_vph > 0, st.inflow * 12 / cap_e, 0)
        side.queue[k] = st.mean_queue
        side.flow[k] = st.outflow * 12
        side.speed[k] = m.net.length_m / np.maximum(st.travel_time_s, 1e-6) * 3.6
        storage = m.storage_eff
        side.over[k] = ((side.vc[k] > 0.9) | (st.mean_queue > 0.5 * np.maximum(storage, 1e-9))) \
            & ~m.is_conn
        side.rows.append({"interval": t, "veh_h": float(side.VH[k]),
                          "total_queue_veh": float(st.mean_queue.sum()),
                          "in_network": float(c["in_network"]),
                          "waiting_at_origin": float(c["waiting_at_origin"]),
                          "completed_cum": float(c["completed"]),
                          "overloaded_roads": int(side.over[k].sum()),
                          "conservation_residual": float(resid)})

    def _side_kpis(self, side: _Side, w: Window, setup: Any) -> dict[str, Any]:
        m = side.model
        net = setup.net
        c_end = _counters(m)
        c_start = side.c_start or c_end
        seg_tff = np.asarray(net.tff_s, float)[m.seg_edge]
        order = np.lexsort((-np.arange(m.S), m.seg_path))
        csum = np.zeros(m.S)
        acc, prev = 0.0, -1
        for s_ in order:
            if m.seg_path[s_] != prev:
                acc, prev = 0.0, m.seg_path[s_]
            acc += seg_tff[s_]
            csum[s_] = acc
        in_net = m.R + m.Q
        pen_s = float((in_net * csum).sum() + (m.W * np.asarray(setup.paths.path_tff)).sum())
        ev = slice(w.t_eval - w.t_active, w.n)
        dep = np.arange(w.t_eval, w.t_demand_end)
        tau = traverse(side.TT, setup.paths.path_edges, dep, w.t_active)
        W_all = side.PT[dep - w.t_active].astype(float)
        plen = route_set(net, setup.paths).path_len_m
        return {
            "strategy": side.strategy,
            "TSTT_veh_h": float(side.VH[ev].sum() + pen_s / 3600.0),
            "TSTT_in_window_veh_h": float(side.VH[ev].sum()),
            "unfinished_penalty_veh_h": pen_s / 3600.0,
            "unfinished_trips": float(in_net.sum() + m.W.sum()),
            "completed_trips": c_end["completed"] - c_start["completed"],
            "generated_trips": c_end["generated"] - c_start["generated"],
            "unserved_trips": c_end["unserved"] - c_start["unserved"],
            "diverted_closure_trips": c_end["diverted_closure"] - c_start["diverted_closure"],
            "mean_tt_min": float((tau * W_all).sum() / max(W_all.sum(), 1e-9) / 60),
            "p95_tt_min": wq(tau.ravel() / 60, W_all.ravel(), 0.95),
            "total_distance_veh_km": float((W_all * plen[None, :]).sum() / 1000),
            "max_queue_veh": float(side.queue[ev].max()),
            "mean_total_queue_veh": float(side.queue[ev].sum(axis=1).mean()),
            "overloaded_road_h": float(side.over[ev].sum() * 5 / 60),
            "max_vc": float(side.vc[ev].max()),
            "adopted_trips": float(getattr(m, "stats", {}).get("adopted_veh", 0.0)),
            "fairness_fallback_trips": float(getattr(m, "stats", {}).get("fallback_veh", 0.0)),
            "max_conservation_residual": side.resid,
        }

    def _results(self, job: _Job, run: dict[str, _Side], w: Window, setup: Any) -> dict[str, Any]:
        b = self._side_kpis(run["baseline"], w, setup)
        t = self._side_kpis(run["treatment"], w, setup)
        delta = {}
        rel = {}
        for k in KPI_KEYS:
            if isinstance(b.get(k), (int, float)) and isinstance(t.get(k), (int, float)):
                delta[k] = t[k] - b[k]
                rel[k] = (t[k] - b[k]) / b[k] if b[k] not in (0, 0.0) else None
        series = []
        for rb, rt in zip(run["baseline"].rows, run["treatment"].rows):
            series.append({"interval": rb["interval"], "sim_time": _hhmm(rb["interval"]),
                           "in_evaluation": w.t_eval <= rb["interval"] < w.t_end,
                           "baseline": {k: v for k, v in rb.items() if k != "interval"},
                           "treatment": {k: v for k, v in rt.items() if k != "interval"},
                           "delta_veh_h": rt["veh_h"] - rb["veh_h"],
                           "delta_total_queue_veh": rt["total_queue_veh"] - rb["total_queue_veh"]})
        return {"kpis": {"baseline": b, "treatment": t, "delta": delta, "relative_delta": rel,
                         "delta_definition": "treatment - baseline"},
                "timeseries": series}

    def _run_emergency(self, job: _Job) -> None:
        """One trajectory (traffic unchanged by the probes), E1 and E2 probes as in
        ``experiments/phase2b/emergency.py``; E3 (simulated signal priority) is not run here."""
        import networkx as nx
        from itertools import islice

        req, spec = job.request, job.emergency
        assert spec is not None
        cfg = self.cfg
        setup = self._setup_provider(cfg)
        net = setup.net
        N = int(net.n_edges)
        index = {str(r): i for i, r in enumerate(net.road_id)}
        plan = self.catalog.plan(spec["scenario_id"], cfg, index)
        od = sim.od_model_for(cfg, setup, plan)
        scale = sim.interval_scale(cfg, plan, req.demand_multiplier)
        sec = int(spec["second_of_day"])
        tb = max(0, sec // 300 - BRANCH_BEFORE)
        t_end = min(IPD, tb + BRANCH_LEN)
        ctx_ = spec.get("context") or {}
        closed_req = np.zeros(N, bool)
        for x in ctx_.get("closed_edges") or []:
            if x in index:
                closed_req[index[x]] = True
        cap_req = np.ones(N)
        for x in ctx_.get("capacity_reduced_edges") or []:
            if x in index:
                cap_req[index[x]] *= float(ctx_.get("capacity_multiplier") or 1.0)
        rain = bool(ctx_.get("rain"))
        wcfg = cfg.get("weather", {}).get("heavy_rain", {})
        rc = float(wcfg.get("capacity_multiplier", 1.0)) if rain else 1.0
        rs = float(wcfg.get("speed_multiplier", 1.0)) if rain else 1.0
        hc = net.edges["highway_class"].astype(str).str.replace("_link", "", regex=False).to_numpy()
        access = (np.isin(hc, ["trunk", "primary", "secondary", "tertiary"])
                  if spec["vehicle_type"] == "fire_service" else np.ones(N, bool))
        bad = _prohibited_pairs(net, REPO_ROOT / "datasets")
        o, dnode = int(spec["origin_node"]), int(spec["destination_node"])

        def graph(w: np.ndarray) -> Any:
            g = nx.DiGraph()
            for i, (u, v) in enumerate(zip(net.source, net.target)):
                if not access[i] or not np.isfinite(w[i]):
                    continue
                u, v = int(u), int(v)
                if not g.has_edge(u, v) or g[u][v]["w"] > w[i]:
                    g.add_edge(u, v, w=float(w[i]), idx=i)
            return g

        def sp(g: Any, a: int, b: int) -> list[int] | None:
            try:
                nodes = nx.dijkstra_path(g, a, b, weight="w")
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                return None
            return [g[x][y]["idx"] for x, y in zip(nodes[:-1], nodes[1:])]

        rng = np.random.default_rng(np.random.SeedSequence(req.seed).spawn(6)[5])
        m = make_policy_engine()(net, setup.paths, cfg)
        m.configure(None, None, req.seed, 0)
        probes: dict[str, dict[str, Any]] = {}
        reachable = sp(graph(np.where(closed_req, np.inf, net.tff_s)), o, dnode) is not None
        veh_h = []
        for t in range(t_end):
            if job.cancel:
                return self._cancelled(job)
            demand = rng.poisson(sim.expected_demand(cfg, od, plan, scale, t)).astype(float)
            cap, spd, closed, _ = sim.interval_conditions(plan, N, t, job.live_frozen, index)
            if t >= tb:
                closed = closed | closed_req
                cap = cap * cap_req * rc
                spd = spd * rs
            t_s, t_e = t * 300.0, (t + 1) * 300.0
            if t >= tb and reachable:
                lt = np.where(closed, np.inf, m.last_tt)
                if t_s <= sec < t_e:
                    cands = []
                    try:
                        for nodes in islice(nx.shortest_simple_paths(net.graph, o, dnode,
                                                                     weight="tff"), 15):
                            e = [net.uv_to_edge[(x, y)] for x, y in zip(nodes[:-1], nodes[1:])]
                            if any((a, b) in bad for a, b in zip(e[:-1], e[1:])) \
                                    or closed[e].any() or not access[e].all():
                                continue
                            cands.append(e)
                            if len(cands) >= 4:
                                break
                    except (nx.NetworkXNoPath, nx.NodeNotFound):
                        pass
                    e1 = cands[int(np.argmin([float(lt[e].sum()) for e in cands]))] if cands else None
                    probes["E1"] = _probe(e1, sec, replan=False)
                    probes["E2"] = _probe(sp(graph(lt), o, dnode), sec, replan=True)
                p2 = probes.get("E2")
                if p2 and p2["status"] == "en_route" and p2["clock"] >= t_s and p2["pos"] < len(
                        p2["route"]) and t_s > sec:
                    node = int(net.source[p2["route"][p2["pos"]]])
                    nr = sp(graph(lt), node, dnode)
                    if nr:
                        p2["route"] = p2["route"][:p2["pos"]] + nr
            m.cap_mult_now = cap
            pt = m.split_demand(demand, m.last_tt, closed)
            st = m.run_interval(pt, cap, spd, closed)
            if t >= tb:
                veh_h.append(float((st.mean_occupancy.sum() + st.counters["waiting_at_origin"])
                                   * STEP_S / 3600.0))
            for p in probes.values():
                if p["status"] != "en_route":
                    continue
                while p["pos"] < len(p["route"]) and p["clock"] < t_e:
                    e = p["route"][p["pos"]]
                    if closed[e]:
                        p["status"] = "blocked_by_closure"
                        break
                    p["clock"] += float(st.travel_time_s[e])
                    p["edges"].append(e)
                    p["pos"] += 1
                if p["pos"] >= len(p["route"]) and p["status"] == "en_route":
                    p["status"] = "arrived"
                elif p["clock"] >= t_end * 300.0 and p["status"] == "en_route":
                    p["status"] = "not_arrived_in_branch"
            job.interval = t
            job.progress = (t + 1) / t_end
        out: dict[str, Any] = {"request": {k: v for k, v in spec.items() if k != "context"},
                               "context": ctx_, "branch": {"start": _hhmm(tb), "end": _hhmm(t_end)},
                               "execution": "single_trajectory_passive_probes",
                               "signal_priority_E3": "not run in the twin (experiments/phase2b/"
                                                     "emergency.py only)"}
        for name in ("E1", "E2"):
            p = probes.get(name)
            ok = p is not None and p["status"] == "arrived"
            out[name] = {"status": "unreachable" if p is None else p["status"],
                         "time_s": (p["clock"] - sec) if ok else None,
                         "distance_m": float(net.length_m[p["edges"]].sum()) if ok else None,
                         "road_ids": [str(net.road_id[e]) for e in p["edges"]] if ok else []}
        t1, t2 = out["E1"]["time_s"], out["E2"]["time_s"]
        out["delta_E2_minus_E1_s"] = (t2 - t1) if t1 is not None and t2 is not None else None
        out["network_veh_h_branch"] = float(sum(veh_h))
        with self._lock:
            job.result = {"kpis": {k: out[k] for k in ("E1", "E2", "delta_E2_minus_E1_s")},
                          "emergency": out, "timeseries": []}
            job.state = "completed"
            job.progress = 1.0
            job.finished = time.monotonic()
            self._persist(job)  # on disk before the state is visible
        self._emit("comparison.completed", {"comparison_id": job.comparison_id,
                                            "kind": job.kind})

    def _cancelled(self, job: _Job) -> None:
        with self._lock:
            job.state = "cancelled"
            job.finished = time.monotonic()
            self._persist(job)  # on disk before the state is visible

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        self.publisher.publish(EventEnvelope(type=event_type, channel=Channel.SIMULATION,
                                             payload={"simulated": True, **payload}))

    def _persist(self, job: _Job) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / f"{job.comparison_id}.json"
        with self._lock:
            data = self._summary(job, full=True)
            frames = self._frames.get(job.comparison_id)
        data["saved_at"] = now_dhaka().isoformat()
        data["engine"] = "scripts/generation/queue_model_v2.py"
        data["dataset_version"] = self.cfg.get("dataset_version")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=_json_default), encoding="utf-8")
        tmp.replace(path)
        if frames is not None:
            npz = self.dir / f"{job.comparison_id}.npz"
            tmpz = self.dir / f"{job.comparison_id}.tmp.npz"
            np.savez_compressed(tmpz, **{k: (v.astype(np.float32) if v.dtype == np.float64
                                             and v.ndim > 1 else v) for k, v in frames.items()})
            tmpz.replace(npz)
        removed = sim.prune_files(self.dir, "cmp_*.json", self.keep_results, keep={path})
        for f in removed:
            f.with_suffix(".npz").unlink(missing_ok=True)

    def _load_frames(self, comparison_id: str) -> dict[str, np.ndarray] | None:
        path = self.dir / f"{comparison_id}.npz"
        if not comparison_id.replace("_", "").isalnum() or not path.is_file():
            return None
        with np.load(path, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}


def _sim_time_iso(interval: int, weekend: bool) -> str:
    import pandas as pd

    start = pd.Timestamp(sim.WEEKEND_START if weekend else sim.WEEKDAY_START, tz=sim.DHAKA_TZ)
    return (start + pd.Timedelta(minutes=5 * int(interval))).isoformat()


def _probe(route: list[int] | None, sec: int, replan: bool) -> dict[str, Any]:
    return {"route": list(route or []), "pos": 0, "clock": float(sec), "replan": replan,
            "edges": [], "status": "en_route" if route else "unreachable"}


def _hhmm(interval: int) -> str:
    m = int(interval) * 5
    return f"{m // 60:02d}:{m % 60:02d}"


def _json_default(o: Any) -> Any:
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def build_comparison_service(ctx: Any, simulation: Any = None, event_bus: Any = None,
                             incident_service: Any = None) -> TwinComparisonService:
    return TwinComparisonService(ctx, simulation, event_bus, incident_service)


# ---- scenario capability matrix (docs/scenario_capability_matrix.md) ---------------------------
_F, _P, _X = "full", "partial", "experimental_only"
_CAP: list[tuple[str, str, str, str, str]] = [
    # (scenario, level, live twin applies, comparison applies, gap)
    ("S01", _F, "midday profile P03 incl. directional bias 0.5", "yes", ""),
    ("S02", _F, "morning peak profile P02", "yes", ""),
    ("S03", _F, "evening peak profile P05", "yes", ""),
    ("S04", _F, "weekend profile P07 (weekend shape x volume factor, Friday calendar, bias 0.5)",
     "yes", "signal plans are the weekday fixed-time plans (no weekend plan exists)"),
    ("S05", _F, "INC001 capacity 0.55 for 18 min", "yes", ""),
    ("S06", _F, "INC031 capacity 0.24 for 98 min", "yes", ""),
    ("S07", _F, "INC051 closure for 158 min", "yes", ""),
    ("S08", _F, "INC096 network-wide capacity 0.86 / speed 0.9 for 209 min", "yes", ""),
    ("S09", _F, "INC106 waterlogging capacity 0.5 for 435 min", "yes", ""),
    ("S10", _F, "extreme peak profile P10 (peaks x1.3)", "yes", ""),
    ("S11", _P, "DIV001 incident context: closure of the source road 08:00-10:00",
     "yes (strategy-driven rerouting of the adopting share around the closure)",
     "fixed-percentage diversion plans (diversion_proportion_pct onto named alternative routes) "
     "are not imposed in the twin; they are evaluated by the network-impact service / "
     "experiments/phase2b/impact.py"),
    ("S12", _F, "demand profile only (no observation consumer in the live twin)",
     "observation layer: 20 % of sensors failed (SF03, fixed seeded set) -> strategies use the "
     "historical same-slot profile there; true state unchanged", ""),
    ("S13", _F, "demand profile only", "observation layer: readings 1 interval late (SF14); true "
     "state unchanged", ""),
    ("S14", _P, "demand profile only", "multiplicative forecast error prediction_sigma on C/E/F",
     "the catalog's 'persistence baseline errors' has no numeric level: the caller sets sigma; "
     "the break-even level needs a sweep of comparisons"),
    ("S15", _F, "demand profile only", "adoption 0-1 per comparison (levels 0/25/50/75/100 = five "
     "comparisons); fluid share instead of hashed trip cohorts (equivalent in a fluid model)", ""),
    ("S16", _P, "demand profile only", "E1 vs E2 passive probes on one trajectory "
     "(POST /twin/emergency-probes)", "simulated signal priority (E3) runs only in "
     "experiments/phase2b/emergency.py"),
    ("S17", _P, "demand profile only", "as S16, with the request's incident context",
     "as S16"),
    ("S18", _P, "demand profile only", "as S16, at the request's PM-rush time", "as S16"),
    ("S19", _F, "INC035 + INC005 from a common start", "yes", ""),
    ("S20", _F, "INC033 capacity 0.25 for 110 min + 180 min recovery", "yes", ""),
]


def scenario_capabilities() -> dict[str, Any]:
    return {
        "simulated": True,
        "levels": {"full": "defining behaviour applied", "partial": "applied in part; gap stated",
                   "experimental_only": "defining behaviour only in experiments/phase2b",
                   "unsupported": "not available"},
        "comparison_execution": TwinComparisonService.EXECUTION,
        "not_applied_anywhere": ["focus_zones of profiles P08/P09 (no S01-S20 scenario uses them)"],
        "scenarios": [{"scenario_id": sid, "level": lvl, "live_twin": live, "comparison": comp,
                       "gap": gap or None} for sid, lvl, live, comp, gap in _CAP],
    }
