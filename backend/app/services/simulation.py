"""Digital-twin simulation service (F02, F10, F12, F14, F21) around the V2.1 queue engine.

The twin runs the canonical engine (``scripts/generation/queue_model_v2.py``) one 5-minute
interval at a time, with the same demand and network-loading loop as
``scripts/diagnostics/sim_harness.py`` (network, zones, OD model and candidate paths come
from the harness's ``Setup``; neither file is modified). Unlike the replay of the stored
history, the twin is **counterfactual**: scenario incidents and the operator's live
incidents (``IncidentService.active_effects()``) change capacity and closures at the next
interval, and the engine reacts (queues, spillback, diversion).

Everything the twin produces is simulated: ``sim_time`` is on the synthetic calendar
(2026-09-01 is a Tuesday; weekend scenarios use Friday 2026-09-04), not wall-clock time.

Lifecycle (all operations verified by ``tests/test_simulation_service.py``)::

    initialize(req)  -> INITIALIZING -> PAUSED at interval 0 (00:00, empty network)
    start(req)       -> initialize + RUNNING at ``req.speed`` simulated s per wall s
    pause()          RUNNING -> PAUSED (after the interval in progress)
    resume()         PAUSED -> RUNNING
    step(n)          PAUSED: advance n intervals as fast as possible (waits up to
                     ``step_wait_s``; longer steps continue in the background)
    reset()          rebuild the engine with the same parameters -> PAUSED at interval 0
                     (same seed => identical states: deterministic)
    stop()           end the run, persist the result JSON, -> IDLE

Determinism: demand is Poisson with ``np.random.SeedSequence(seed).spawn(6)[5]`` (as in the
harness); the network, zones and path set are built once with the configuration's seed
(42, the V2.1 dataset seed) and shared by every run. Live operator incidents depend on
wall-clock time, so a run with ``apply_live_incidents`` is only reproducible if no live
incident changed during the run (each frame reports ``live_incidents``).

Strategy hook: ``build_simulation_service(..., strategies={"name": factory})`` where
``factory(base_cls) -> cls`` returns an engine class (a subclass of ``QueueModelV2``
overriding, e.g., ``split_demand`` for route choice). After construction the engine gets
``engine.adoption = request.adoption``. ``"baseline"`` (the unmodified engine) is always
available; route-choice strategies live in ``backend/app/intelligence/`` (not wired here).

Settings (environment): ``TRANSITIQ_SIM_RUNS_DIR`` (default ``backend/var/runs``),
``TRANSITIQ_SIM_PREWARM`` (default true: build the 25 s network setup in the background at
startup), ``TRANSITIQ_SIM_STEP_WAIT_S`` (default 10), ``TRANSITIQ_SIM_PUBLISH_FRAMES``
(default true).
"""

from __future__ import annotations

import copy
import json
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.errors import AppError
from app.core.security import Principal
from app.core.timeutils import DHAKA_TZ, now_dhaka
from app.domains.base import ServiceStatus
from app.domains.simulation import (
    INFO,
    ScenarioSummary,
    SimulationStartRequest,
    SimulationState,
    SimulationStatus,
    SimulationStepRequest,
)
from app.realtime.events import Channel, EventEnvelope
from app.realtime.publish import Publisher

logger = logging.getLogger("transitiq.simulation")

BACKEND_DIR = Path(__file__).resolve().parents[2]
INTERVAL_MINUTES = 5
IPD = 24 * 60 // INTERVAL_MINUTES
WEEKDAY_START = "2026-09-01"   # Tuesday (synthetic calendar of the V2.1 dataset)
WEEKEND_START = "2026-09-04"   # Friday (Bangladesh weekend)
EngineFactory = Callable[[type], type]


class SimulationSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRANSITIQ_", extra="ignore", env_file=None)

    sim_runs_dir: Path = BACKEND_DIR / "var" / "runs"
    sim_prewarm: bool = True
    sim_step_wait_s: float = Field(default=10.0, ge=0)
    sim_publish_frames: bool = True
    sim_keep_runs: int = Field(default=20, ge=1, le=1000)


# ---- network setup cache (k-shortest paths take ~25 s; built once per process) ------------
_SETUP_LOCK = threading.Lock()
_SETUP_CACHE: dict[str, Any] = {}


REPO_ROOT = BACKEND_DIR.parent


def ensure_engine_importable(repo_root: Path = REPO_ROOT) -> None:
    """Make ``scripts.*`` (canonical engine, harness) importable when the server runs from
    ``backend/`` (pytest adds the root via ``pythonpath``; uvicorn does not)."""
    import importlib
    import sys

    root = str(Path(repo_root).resolve())
    if root not in sys.path:
        sys.path.insert(0, root)
    mod = sys.modules.get("scripts")
    if mod is not None and getattr(mod, "__file__", None) is None:
        # a namespace package picked up from elsewhere (e.g. .venv/Scripts) shadows ours
        for name in [n for n in sys.modules if n == "scripts" or n.startswith("scripts.")]:
            del sys.modules[name]
    importlib.invalidate_caches()


def load_engine_config(version: str | None = "v2.1") -> dict:
    ensure_engine_importable()
    from scripts.common import DATASET_VERSIONS, load_config

    return load_config(version=version if version in DATASET_VERSIONS else "v2.1")


def get_setup(cfg: dict) -> Any:
    """The harness ``Setup`` for ``cfg`` (cached by dataset version and seed)."""
    key = f"{cfg.get('dataset_version')}:{cfg['project'].get('random_seed', 42)}"
    with _SETUP_LOCK:
        if key not in _SETUP_CACHE:
            from scripts.diagnostics.sim_harness import Setup

            t0 = time.perf_counter()
            _SETUP_CACHE[key] = Setup(cfg, int(cfg["project"].get("random_seed", 42)))
            logger.info("simulation network setup built",
                        extra={"seconds": round(time.perf_counter() - t0, 1), "key": key})
        return _SETUP_CACHE[key]


def _interval_of(hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    return (h * 60 + m) // INTERVAL_MINUTES


# ---- scenarios ----------------------------------------------------------------------------
@dataclass
class ScenarioPlan:
    """Scenario effects resolved to simulation-edge indices and intervals of the day."""

    scenario: dict[str, Any]
    hourly_profile: np.ndarray
    volume_scale: float
    weekend: bool
    end_interval: int
    incidents: list[dict[str, Any]] = field(default_factory=list)   # per-road
    network: list[dict[str, Any]] = field(default_factory=list)     # network-wide (rain)
    support: str = "full"
    notes: str = ""
    od_bias: float | None = None          # profile directional_peak_bias (None = configured)
    profile_id: str | None = None
    focus_zones: list[str] | None = None  # recorded; no S01-S20 scenario uses a focus profile


_OD_CACHE: dict[tuple[str, float], Any] = {}
_OD_LOCK = threading.Lock()


def od_model_for(cfg: dict, setup: Any, plan: ScenarioPlan) -> Any:
    """OD model with the profile's ``directional_peak_bias`` (cached; the configured bias reuses
    the setup's model). Rebuilding the OD matrices is cheap (zones and paths are unchanged)."""
    bias = plan.od_bias
    if bias is None or abs(bias - float(cfg["demand"]["directional_peak_bias"])) < 1e-12:
        return setup.od
    key = (str(id(setup)), round(float(bias), 6))
    with _OD_LOCK:
        if key not in _OD_CACHE:
            from scripts.generation import demand as dm

            c = copy.deepcopy(cfg)
            c["demand"]["directional_peak_bias"] = float(bias)
            od = dm.build_od_model(setup.zones, c)
            if list(od.od_pairs) != list(setup.od.od_pairs):  # path set is indexed by OD pair
                raise RuntimeError("OD pair order changed with the bias")
            _OD_CACHE.clear()  # bounded: keep one alternative model
            _OD_CACHE[key] = od
        return _OD_CACHE[key]


def interval_scale(cfg: dict, plan: ScenarioPlan, demand_multiplier: float) -> float:
    """Trips per interval per unit of hourly multiplier.

    The profiles' ``hourly_multipliers`` are absolute shapes relative to the configured weekday
    profile (``scripts/generation/build_scenarios.py::peak_profiles``): P10 already carries its
    x1.3 peaks, so ``demand_scale_vs_base`` is descriptive and not applied again. The weekend
    profile is normalised like the V2.1 generator does (weekend profile sum, times the weekend
    volume factor)."""
    dcfg = cfg["demand"]
    vol = float(dcfg["base_daily_trips"]) * float(demand_multiplier)
    if plan.weekend:
        return vol * float(dcfg["weekend_volume_factor"]) / float(
            np.sum(dcfg["weekend_hourly_profile"])) / (60 / INTERVAL_MINUTES)
    return vol / float(np.sum(dcfg["weekday_hourly_profile"])) / (60 / INTERVAL_MINUTES)


def expected_demand(cfg: dict, od: Any, plan: ScenarioPlan, scale: float, interval: int
                    ) -> np.ndarray:
    from scripts.generation import demand as dm

    hour = (interval % IPD) * INTERVAL_MINUTES // 60
    a, b = dm.hourly_mix(hour, cfg)
    return (od.m_off * (1 - min(1.0, a + b)) + od.m_am * a + od.m_pm * b) * (
        scale * float(plan.hourly_profile[hour]))


def _support(scen: dict) -> tuple[str, str]:
    cfg = scen.get("incident_configuration")
    if cfg is None:
        return "full", "demand profile only (no incident in the scenario)"
    if "affected_edge_id" in cfg or "incidents" in cfg:
        return "full", "scenario incident(s) applied as capacity multipliers / closures"
    if "diversion_id" in cfg:
        return "partial", ("the diversion's incident context (closure of the source road, "
                           "diversion_scenarios.parquet) is applied; strategy-driven rerouting is "
                           "evaluated with /twin/comparisons; fixed-percentage diversion plans are "
                           "not imposed in the twin")
    if "sensor_profile" in cfg:
        return "demand_only", ("the live twin has no observation consumer; the sensor profile "
                               "is applied by /twin/comparisons (observation layer)")
    if "forecast_error" in cfg or "adoption_levels" in cfg:
        return "demand_only", ("evaluated by /twin/comparisons (prediction error / adoption "
                               "parameters); the live twin runs the demand profile")
    return "demand_only", ("the scenario's special configuration (" + ", ".join(sorted(cfg))
                           + ") is evaluated outside the twin (experiments); the twin runs its "
                           "demand profile only")


class ScenarioCatalog:
    def __init__(self, scenarios_dir: Path) -> None:
        self.dir = Path(scenarios_dir)
        self._catalog: list[dict[str, Any]] | None = None
        self._profiles: dict[str, dict[str, Any]] | None = None
        self._library: dict[str, dict[str, Any]] | None = None

    def _json(self, name: str) -> Any:
        path = self.dir / name
        if not path.is_file():
            raise AppError(503, "DATASET_UNAVAILABLE", f"{name} is missing.", {"dataset": name})
        return json.loads(path.read_text(encoding="utf-8"))

    @property
    def scenarios(self) -> list[dict[str, Any]]:
        if self._catalog is None:
            self._catalog = list(self._json("scenario_catalog.json")["scenarios"])
        return self._catalog

    @property
    def profiles(self) -> dict[str, dict[str, Any]]:
        if self._profiles is None:
            self._profiles = {p["profile_id"]: p
                              for p in self._json("peak_hour_profiles.json")["profiles"]}
        return self._profiles

    @property
    def library(self) -> dict[str, dict[str, Any]]:
        if self._library is None:
            df = pd.read_parquet(self.dir / "incident_library.parquet", columns=[
                "incident_id", "incident_type", "affected_edge_id", "start_time",
                "duration_minutes", "capacity_multiplier", "speed_multiplier",
                "closure_status"])
            self._library = {r["incident_id"]: r for r in df.to_dict("records")}
        return self._library

    def diversion(self, diversion_id: str) -> dict[str, Any] | None:
        path = self.dir / "diversion_scenarios.parquet"
        if not path.is_file():
            return None
        df = pd.read_parquet(path, columns=["diversion_id", "source_road", "start_time",
                                            "duration_minutes", "incident_context",
                                            "incident_capacity_multiplier"])
        rows = df[df["diversion_id"] == diversion_id]
        return None if rows.empty else rows.iloc[0].to_dict()

    def get(self, scenario_id: str) -> dict[str, Any]:
        for s in self.scenarios:
            if s["scenario_id"] == scenario_id:
                return s
        raise AppError(404, "NOT_FOUND", "Unknown scenario.", {"scenario_id": scenario_id,
                       "available": [s["scenario_id"] for s in self.scenarios]})

    def summaries(self) -> list[ScenarioSummary]:
        out = []
        for s in self.scenarios:
            support, notes = _support(s)
            strategies = [x for x in (s.get("reference_strategy"),
                                      s.get("future_intervention_strategy")) if x]
            out.append(ScenarioSummary(
                scenario_id=s["scenario_id"], title=s["name"], purpose=s.get("research_purpose"),
                strategies=strategies, description=s.get("description"),
                demand_profile=s.get("demand_profile"), start_time=s.get("start_time"),
                duration_minutes=s.get("duration_minutes"),
                recovery_duration_minutes=s.get("recovery_duration_minutes"),
                random_seed=s.get("random_seed"), affected_roads=list(s.get("affected_roads") or []),
                incident_configuration=s.get("incident_configuration"),
                evaluation_metrics=list(s.get("evaluation_metrics") or []),
                implementation_status=s.get("implementation_status"),
                twin_support=support, twin_notes=notes))
        return out

    def plan(self, scenario_id: str, cfg: dict, sim_index: dict[str, int]) -> ScenarioPlan:
        scen = self.get(scenario_id)
        profile = self.profiles.get(scen.get("demand_profile") or "", None)
        dcfg = cfg["demand"]
        weekend = profile is not None and profile.get("name") == "weekend"
        hourly = np.array(profile["hourly_multipliers"] if profile else
                          dcfg["weekday_hourly_profile"], float)
        scale = float(profile.get("demand_scale_vs_base", 1.0)) if profile else 1.0
        start = _interval_of(scen.get("start_time") or "08:00")
        end = min(IPD, start + (int(scen.get("duration_minutes") or 0)
                                + int(scen.get("recovery_duration_minutes") or 0))
                  // INTERVAL_MINUTES)
        support, notes = _support(scen)
        plan = ScenarioPlan(scen, hourly, scale, weekend, max(end, start + 1),
                            support=support, notes=notes,
                            od_bias=float(profile["directional_peak_bias"]) if profile else None,
                            profile_id=profile.get("profile_id") if profile else None,
                            focus_zones=profile.get("focus_zones") if profile else None)
        ic = scen.get("incident_configuration") or {}
        entries: list[tuple[dict[str, Any], str]] = []
        if "affected_edge_id" in ic:
            lib = self.library.get(ic.get("incident_id", ""), {})
            entries.append(({**lib, **{"affected_edge_id": ic["affected_edge_id"],
                                       "duration_minutes": ic["duration_minutes"],
                                       "capacity_multiplier": ic["capacity_multiplier"],
                                       "incident_id": ic.get("incident_id")}},
                            ic["start_time"]))
        if "diversion_id" in ic:
            div = self.diversion(ic["diversion_id"])
            if div is not None and str(div.get("incident_context")) == "complete_road_closure":
                entries.append(({"incident_id": ic["diversion_id"], "affected_edge_id":
                                 div["source_road"], "duration_minutes": int(div["duration_minutes"]),
                                 "capacity_multiplier": float(div["incident_capacity_multiplier"]),
                                 "speed_multiplier": 1.0}, str(div["start_time"])))
        for inc_id in ic.get("incidents", []):
            lib = self.library.get(inc_id)
            if lib is None:
                raise AppError(500, "SCENARIO_INVALID", "Scenario references an unknown "
                               "incident template.", {"incident_id": inc_id})
            entries.append((lib, ic.get("common_start_time") or lib["start_time"]))
        for inc, start_hhmm in entries:
            s_int = _interval_of(start_hhmm)
            e_int = s_int + int(inc["duration_minutes"]) // INTERVAL_MINUTES
            cap = float(inc["capacity_multiplier"])
            spd = float(inc.get("speed_multiplier") or 1.0)
            item = {"incident_id": inc.get("incident_id"), "start": s_int, "end": e_int,
                    "capacity_multiplier": cap, "speed_multiplier": spd if spd > 0 else 1.0,
                    "closed": cap == 0.0}
            if inc["affected_edge_id"] == "ALL":
                plan.network.append(item)
                continue
            road = inc["affected_edge_id"]
            if road not in sim_index:
                raise AppError(500, "SCENARIO_INVALID", "Scenario road is not in the simulation "
                               "network.", {"road_id": road})
            plan.incidents.append({**item, "road_id": road, "edge": sim_index[road]})
        return plan


def interval_conditions(plan: ScenarioPlan, n_edges: int, i: int,
                        live: dict[str, dict] | None = None, index: dict[str, int] | None = None
                        ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """(capacity multiplier, speed multiplier, closed mask, live incident ids) for interval ``i``.

    Network-wide effects multiply; road incidents (scenario and live) combine by minimum (rule
    of the V2.1 generator); any closure closes the road; live speed multipliers multiply."""
    cap = np.ones(n_edges)
    spd = np.ones(n_edges)
    closed = np.zeros(n_edges, bool)
    for net_inc in plan.network:
        if net_inc["start"] <= i < net_inc["end"]:
            cap *= net_inc["capacity_multiplier"]
            spd *= net_inc["speed_multiplier"]
    inc_cap = np.ones(n_edges)
    for inc in plan.incidents:
        if inc["start"] <= i < inc["end"]:
            if inc["closed"]:
                closed[inc["edge"]] = True
            else:
                inc_cap[inc["edge"]] = min(inc_cap[inc["edge"]], inc["capacity_multiplier"])
    live_ids: list[str] = []
    for road, eff in (live or {}).items():
        e = (index or {}).get(road)
        if e is None:
            continue
        live_ids.extend(eff.get("incident_ids", []))
        if eff.get("closed"):
            closed[e] = True
        else:
            inc_cap[e] = min(inc_cap[e], float(eff.get("capacity_multiplier", 1.0)))
        spd[e] *= max(float(eff.get("speed_multiplier", 1.0)), 0.05)
    return cap * inc_cap, spd, closed, live_ids


# ---- the steppable twin -------------------------------------------------------------------
class DigitalTwin:
    """One deterministic run: state, demand and interval stepping (single-threaded)."""

    def __init__(self, cfg: dict, setup: Any, plan: ScenarioPlan, seed: int,
                 demand_multiplier: float = 1.0, engine_cls: type | None = None,
                 adoption: float | None = None,
                 live_effects: Callable[[], dict[str, dict]] | None = None) -> None:
        from scripts.generation import demand as dm
        from scripts.generation.queue_model_v2 import QueueModelV2

        self.cfg = copy.deepcopy(cfg)
        self.setup, self.plan, self.seed = setup, plan, int(seed)
        self.dm = dm
        self.net = setup.net
        self.N = int(self.net.n_edges)
        self.road_ids = [str(r) for r in self.net.road_id]
        self.index = {r: i for i, r in enumerate(self.road_ids)}
        cls = engine_cls or QueueModelV2
        self.model = cls(setup.net, setup.paths, self.cfg)
        if adoption is not None:
            self.model.adoption = adoption
        self.live_effects = live_effects
        self.demand_multiplier = float(demand_multiplier)
        ss = np.random.SeedSequence(self.seed)
        self.rng_poi = np.random.default_rng(ss.spawn(6)[5])
        self.od = od_model_for(self.cfg, setup, plan)
        self.scale = interval_scale(self.cfg, plan, self.demand_multiplier)
        self.dt = INTERVAL_MINUTES * 60.0
        self.storage = getattr(self.model, "storage_eff", self.net.storage_veh)
        self.start_ts = pd.Timestamp(WEEKEND_START if plan.weekend else WEEKDAY_START,
                                     tz=DHAKA_TZ)
        self.interval = 0
        self.total_intervals = plan.end_interval
        self.last: dict[str, Any] | None = None
        self.max_abs_residual = 0.0
        self.step_ms: deque[float] = deque(maxlen=IPD)  # bounded (one day of intervals)
        self.kpi_rows: list[dict[str, Any]] = []

    @property
    def done(self) -> bool:
        return self.interval >= self.total_intervals

    def sim_time(self, interval: int | None = None) -> pd.Timestamp:
        return self.start_ts + pd.Timedelta(minutes=INTERVAL_MINUTES * (
            self.interval if interval is None else interval))

    def _multipliers(self, i: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
        live = self.live_effects() if self.live_effects is not None else None
        return interval_conditions(self.plan, self.N, i, live, self.index)

    def step(self) -> dict[str, Any]:
        """Advance one interval and return the frame (compact per-edge arrays + KPIs)."""
        if self.done:
            raise AppError(409, "CONFLICT", "The run reached the end of its horizon.")
        t0 = time.perf_counter()
        i = self.interval
        cap_mult, spd_mult, closed, live_ids = self._multipliers(i)
        expected = expected_demand(self.cfg, self.od, self.plan, self.scale, i)
        realised = self.rng_poi.poisson(expected).astype(float)
        self.model.cap_mult_now = cap_mult  # read by policy engines (strategy hook)
        path_trips = self.model.split_demand(realised, self.model.last_tt, closed)
        st = self.model.run_interval(path_trips, cap_mult, spd_mult, closed)
        c = dict(st.counters)
        resid = c["generated"] - (c["completed"] + c["diverted_closure"] + c["diverted_gridlock"]
                                  + c["unserved"] + c["waiting_at_origin"] + c["in_network"])
        occ, out = st.mean_occupancy, st.outflow
        vkt = float((out * self.net.length_m).sum() / 1000.0)
        vht = float(occ.sum() * self.dt / 3600.0)
        speed = self.net.length_m / np.maximum(st.travel_time_s, 1e-6) * 3.6
        congestion = np.where(self.storage > 0, occ / np.maximum(self.storage, 1e-9), 0.0)
        self.interval += 1
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.step_ms.append(elapsed_ms)
        self.max_abs_residual = max(self.max_abs_residual, abs(float(resid)))
        kpis = {
            "interval": i, "sim_time": self.sim_time(i).isoformat(),
            "trips_generated_interval": float(realised.sum()),
            "network_speed_kph": vkt / vht if vht > 0 else None, "vkt": vkt, "vht": vht,
            "total_queue_veh": float(st.mean_queue.sum()),
            "max_edge_queue_veh": float(st.end_queue.max()),
            "closed_edges": int(closed.sum()), "live_incidents": len(set(live_ids)),
            "counters": {k: float(v) for k, v in c.items()},
            "conservation_residual": float(resid), "step_ms": round(elapsed_ms, 2),
        }
        self.kpi_rows.append(kpis)
        self.last = {
            "interval": i, "sim_time": self.sim_time(i).isoformat(),
            "speed_kph": np.round(speed, 2), "flow_vph": np.round(out * 3600.0 / self.dt, 1),
            "queue_veh": np.round(st.mean_queue, 2), "congestion": np.round(
                np.clip(congestion, 0, 1), 3), "closed": closed.copy(),
            "capacity_multiplier": np.round(cap_mult, 3), "kpis": kpis,
        }
        return self.last

    def state_arrays(self) -> dict[str, Any] | None:
        return self.last

    def step_time_summary(self) -> dict[str, float]:
        if not self.step_ms:
            return {}
        arr = np.array(self.step_ms)
        return {"last": round(float(arr[-1]), 2), "mean": round(float(arr.mean()), 2),
                "p95": round(float(np.percentile(arr, 95)), 2), "max": round(float(arr.max()), 2),
                "n": float(len(arr))}


# ---- service ------------------------------------------------------------------------------
@dataclass
class _Run:
    run_id: str
    request: SimulationStartRequest
    actor: str
    created_at: str
    twin: DigitalTwin | None = None
    state: SimulationState = SimulationState.INITIALIZING
    target: int | None = None       # step target interval (None = no pending step)
    error: str | None = None
    result_path: str | None = None


class SimulationServiceImpl:
    info = INFO
    implementation = "queue-model-v2-digital-twin"

    def __init__(self, ctx: Any, event_bus: Any = None, incident_service: Any = None,
                 settings: SimulationSettings | None = None,
                 strategies: dict[str, EngineFactory] | None = None,
                 cfg: dict | None = None, setup_provider: Callable[[dict], Any] | None = None
                 ) -> None:
        self.ctx = ctx
        self.settings = settings or SimulationSettings()
        self.incident_service = incident_service
        self.publisher = Publisher(event_bus)
        self.catalog = ScenarioCatalog(Path(ctx.scenarios_dir))
        self.strategies: dict[str, EngineFactory] = {"baseline": lambda base: base}
        self.strategies.update(strategies or {})
        self._cfg = cfg
        self._setup_provider = setup_provider or get_setup
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._run: _Run | None = None
        self._worker: threading.Thread | None = None
        self._shutdown = False
        self._setup_error: str | None = None

    # ---- infrastructure -------------------------------------------------------------------
    @property
    def cfg(self) -> dict:
        if self._cfg is None:
            self._cfg = load_engine_config(getattr(self.ctx, "version", "v2.1"))
        return self._cfg

    def prewarm(self) -> threading.Thread:
        def build() -> None:
            try:
                self._setup_provider(self.cfg)
            except Exception as exc:  # noqa: BLE001
                self._setup_error = f"{type(exc).__name__}: {exc}"
                logger.exception("simulation setup failed")

        thread = threading.Thread(target=build, name="sim-prewarm", daemon=True)
        thread.start()
        return thread

    def status(self) -> ServiceStatus:
        if self._setup_error:
            return ServiceStatus.ERROR
        if self._run is not None and self._run.state is SimulationState.FAILED:
            return ServiceStatus.DEGRADED
        return ServiceStatus.AVAILABLE

    def close(self, timeout: float = 5.0) -> None:
        """Stop the worker thread (call at application shutdown)."""
        with self._lock:
            self._shutdown = True
            self._wake.notify_all()
            worker = self._worker
        if worker is not None:
            worker.join(timeout)

    # ---- queries ---------------------------------------------------------------------------
    def list_scenarios(self) -> list[ScenarioSummary]:
        return self.catalog.summaries()

    def current(self) -> SimulationStatus:
        with self._lock:
            return self._status()

    def _status(self) -> SimulationStatus:
        run = self._run
        if run is None:
            return SimulationStatus(run_id=None, sim_time=None, state=SimulationState.IDLE)
        twin = run.twin
        req = run.request
        last = twin.kpi_rows[-1] if twin and twin.kpi_rows else None
        return SimulationStatus(
            run_id=run.run_id, state=run.state,
            sim_time=twin.sim_time().to_pydatetime() if twin else None,
            scenario_id=req.scenario_id, seed=req.seed, strategy=req.strategy,
            demand_multiplier=req.demand_multiplier, speed=req.speed,
            interval=twin.interval if twin else 0,
            total_intervals=twin.total_intervals if twin else None,
            progress=round(twin.interval / twin.total_intervals, 4) if twin else 0.0,
            step_time_ms=twin.step_time_summary() if twin else None,
            kpis={k: v for k, v in last.items() if k != "counters"} | {
                "counters": last["counters"],
                "max_abs_conservation_residual": twin.max_abs_residual} if last and twin else None,
            live_incidents_applied=last["live_incidents"] if last else None,
            result_path=run.result_path, error=run.error)

    def state(self) -> dict[str, Any]:
        """Per-edge state of the last completed interval (simulated)."""
        with self._lock:
            run = self._run
            if run is None or run.twin is None or run.twin.last is None:
                raise AppError(409, "CONFLICT", "No simulated interval yet; initialise and step.")
            last = run.twin.last
            return {
                "run_id": run.run_id, "simulated": True, "interval": last["interval"],
                "sim_time": last["sim_time"], "road_ids": run.twin.road_ids,
                "speed_kph": last["speed_kph"].tolist(), "flow_vph": last["flow_vph"].tolist(),
                "queue_veh": last["queue_veh"].tolist(), "congestion": last["congestion"].tolist(),
                "closed": [int(x) for x in np.nonzero(last["closed"])[0]],
                "capacity_multiplier": last["capacity_multiplier"].tolist(),
                "kpis": last["kpis"],
                "max_abs_conservation_residual": run.twin.max_abs_residual,
            }

    def list_runs(self) -> list[dict[str, Any]]:
        out = []
        for path in sorted(Path(self.settings.sim_runs_dir).glob("run_*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                out.append({k: data.get(k) for k in ("run_id", "scenario_id", "seed", "strategy",
                                                     "state", "intervals", "saved_at")})
            except (OSError, ValueError):
                continue
        return out

    def run_result(self, run_id: str) -> dict[str, Any]:
        if not run_id.replace("_", "").isalnum():
            raise AppError(422, "VALIDATION_ERROR", "Invalid run id.")
        path = Path(self.settings.sim_runs_dir) / f"run_{run_id}.json"
        if not path.is_file():
            raise AppError(404, "NOT_FOUND", "Unknown run.", {"run_id": run_id})
        return json.loads(path.read_text(encoding="utf-8"))

    # ---- commands --------------------------------------------------------------------------
    def initialize(self, request: SimulationStartRequest, actor: str | Principal,
                   run: bool = False) -> SimulationStatus:
        name = actor.name if isinstance(actor, Principal) else str(actor)
        if request.strategy not in self.strategies:
            raise AppError(422, "UNKNOWN_STRATEGY", "Unknown simulation strategy.",
                           {"strategy": request.strategy, "available": sorted(self.strategies)})
        self.catalog.get(request.scenario_id)  # 404 early
        self.publisher.capture_loop()
        with self._lock:
            if self._run is not None and self._run.state in (SimulationState.RUNNING,
                                                             SimulationState.INITIALIZING):
                raise AppError(409, "CONFLICT", "A run is in progress; pause or stop it first.",
                               {"run_id": self._run.run_id, "state": self._run.state.value})
            if self._run is not None and self._run.twin is not None:
                self._persist(self._run)
            self._run = _Run(run_id=now_dhaka().strftime("%Y%m%dT%H%M%S") + "_"
                             + uuid.uuid4().hex[:6], request=request, actor=name,
                             created_at=now_dhaka().isoformat())
            self._run.target = -1 if run else None  # -1: run continuously once built
            self._ensure_worker()
            self._wake.notify_all()
            status = self._status()
        logger.info("simulation initialising", extra={"run_id": status.run_id,
                                                      "scenario_id": request.scenario_id,
                                                      "seed": request.seed, "actor": name})
        return status

    def start(self, request: SimulationStartRequest, actor: str | Principal) -> SimulationStatus:
        return self.initialize(request, actor, run=True)

    def _require(self, *states: SimulationState) -> _Run:
        run = self._run
        if run is None:
            raise AppError(409, "CONFLICT", "No simulation run; initialise one first.")
        if states and run.state not in states:
            raise AppError(409, "CONFLICT", f"Not allowed while the run is {run.state.value}.",
                           {"state": run.state.value, "allowed": [s.value for s in states]})
        return run

    def pause(self, actor: str | Principal) -> SimulationStatus:
        with self._lock:
            run = self._require(SimulationState.RUNNING, SimulationState.PAUSED)
            run.target = None
            if run.state is SimulationState.RUNNING:
                run.state = SimulationState.PAUSED
            self._wake.notify_all()
            return self._status()

    def resume(self, actor: str | Principal) -> SimulationStatus:
        with self._lock:
            run = self._require(SimulationState.PAUSED)
            run.target = -1
            run.state = SimulationState.RUNNING
            self._wake.notify_all()
            return self._status()

    def step(self, request: SimulationStepRequest, actor: str | Principal) -> SimulationStatus:
        with self._lock:
            run = self._require(SimulationState.PAUSED)
            assert run.twin is not None
            target = min(run.twin.interval + request.intervals, run.twin.total_intervals)
            if target == run.twin.interval:
                raise AppError(409, "CONFLICT", "The run reached the end of its horizon.")
            run.target = target
            run.state = SimulationState.RUNNING
            self._wake.notify_all()
            deadline = time.monotonic() + self.settings.sim_step_wait_s
            while (run is self._run and run.state is SimulationState.RUNNING
                   and run.target == target):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._wake.wait(remaining)
            return self._status()

    def reset(self, actor: str | Principal) -> SimulationStatus:
        with self._lock:
            run = self._require(SimulationState.PAUSED, SimulationState.COMPLETED,
                                SimulationState.FAILED, SimulationState.RUNNING)
            request = run.request
            run.target = None
            run.state = SimulationState.PAUSED  # stops the worker loop for this run
        return self.initialize(request, actor)

    def stop(self, actor: str | Principal) -> SimulationStatus:
        with self._lock:
            run = self._require()
            if run.state is SimulationState.INITIALIZING:
                raise AppError(409, "CONFLICT", "The run is still initialising.")
            run.target = None
            if run.state is SimulationState.RUNNING:
                run.state = SimulationState.PAUSED
            self._persist(run)
            status = self._status()
            self._run = None
            self._wake.notify_all()
        return status.model_copy(update={"state": SimulationState.IDLE})

    # ---- worker ----------------------------------------------------------------------------
    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._shutdown = False
            self._worker = threading.Thread(target=self._loop, name="sim-worker", daemon=True)
            self._worker.start()

    def _build(self, run: _Run) -> DigitalTwin:
        req = run.request
        cfg = self.cfg
        setup = self._setup_provider(cfg)
        plan = self.catalog.plan(req.scenario_id, cfg, {str(r): i for i, r in
                                                        enumerate(setup.net.road_id)})
        from scripts.generation.queue_model_v2 import QueueModelV2

        engine_cls = self.strategies[req.strategy](QueueModelV2)
        live = None
        if req.apply_live_incidents and self.incident_service is not None and hasattr(
                self.incident_service, "active_effects"):
            live = self.incident_service.active_effects
        return DigitalTwin(cfg, setup, plan, req.seed, req.demand_multiplier, engine_cls,
                           req.adoption, live)

    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._shutdown and not self._has_work():
                    self._wake.wait(1.0)
                if self._shutdown:
                    return
                run = self._run
                assert run is not None
                needs_build = run.state is SimulationState.INITIALIZING
            if needs_build:
                self._do_build(run)
                continue
            self._do_step(run)

    def _has_work(self) -> bool:
        run = self._run
        return run is not None and (run.state is SimulationState.INITIALIZING
                                    or run.state is SimulationState.RUNNING)

    def _do_build(self, run: _Run) -> None:
        try:
            twin = self._build(run)
        except Exception as exc:  # noqa: BLE001
            self._fail(run, exc)
            return
        with self._lock:
            if run is not self._run:
                return
            run.twin = twin
            if run.target == -1:
                run.state = SimulationState.RUNNING
            else:
                run.target = None
                run.state = SimulationState.PAUSED
            self._wake.notify_all()
            status = self._status()
        self._emit("simulation.initialized", status.model_dump(mode="json"))

    def _do_step(self, run: _Run) -> None:
        t_wall = time.perf_counter()
        try:
            with self._lock:
                if run is not self._run or run.state is not SimulationState.RUNNING:
                    return
                twin = run.twin
                assert twin is not None
                frame = twin.step()
                finished = twin.done
                reached = run.target is not None and run.target >= 0 and \
                    twin.interval >= run.target
                if finished:
                    run.state = SimulationState.COMPLETED
                    run.target = None
                    self._persist(run)
                elif reached:
                    run.state = SimulationState.PAUSED
                    run.target = None
                paced = run.target == -1 and not finished
                speed = run.request.speed
                self._wake.notify_all()
        except Exception as exc:  # noqa: BLE001
            self._fail(run, exc)
            return
        if self.settings.sim_publish_frames:
            self._emit("simulation.frame", self._frame_payload(run, frame))
        if finished:
            self._emit("simulation.completed", self.current().model_dump(mode="json"))
        if paced:
            wait = INTERVAL_MINUTES * 60.0 / float(speed) - (time.perf_counter() - t_wall)
            if wait > 0:
                with self._lock:
                    self._wake.wait(wait)  # pause/stop/shutdown wake the worker early

    def _frame_payload(self, run: _Run, frame: dict[str, Any]) -> dict[str, Any]:
        return {"run_id": run.run_id, "simulated": True, "scenario_id": run.request.scenario_id,
                "interval": frame["interval"], "sim_time": frame["sim_time"],
                "speed_kph": frame["speed_kph"].tolist(),
                "queue_veh": frame["queue_veh"].tolist(),
                "congestion": frame["congestion"].tolist(),
                "closed": [int(x) for x in np.nonzero(frame["closed"])[0]],
                "kpis": frame["kpis"]}

    def _fail(self, run: _Run, exc: Exception) -> None:
        logger.exception("simulation run failed", extra={"run_id": run.run_id})
        with self._lock:
            run.state = SimulationState.FAILED
            run.error = (exc.message if isinstance(exc, AppError)
                         else f"{type(exc).__name__}: {exc}")[:500]
            run.target = None
            self._wake.notify_all()
        self._emit("simulation.failed", {"run_id": run.run_id, "error": run.error})

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        self.publisher.publish(EventEnvelope(type=event_type, channel=Channel.SIMULATION,
                                             payload=payload))

    def _persist(self, run: _Run) -> None:
        twin = run.twin
        if twin is None:
            return
        out_dir = Path(self.settings.sim_runs_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"run_{run.run_id}.json"
        data = {
            "run_id": run.run_id, "simulated": True, "state": run.state.value,
            "scenario_id": run.request.scenario_id, "seed": run.request.seed,
            "strategy": run.request.strategy, "adoption": run.request.adoption,
            "demand_multiplier": run.request.demand_multiplier,
            "apply_live_incidents": run.request.apply_live_incidents,
            "actor": run.actor, "created_at": run.created_at, "saved_at": now_dhaka().isoformat(),
            "engine": "scripts/generation/queue_model_v2.py",
            "dataset_version": self.cfg.get("dataset_version"),
            "intervals": twin.interval, "total_intervals": twin.total_intervals,
            "scenario_incidents": twin.plan.incidents, "network_effects": twin.plan.network,
            "twin_support": twin.plan.support,
            "max_abs_conservation_residual": twin.max_abs_residual,
            "step_time_ms": twin.step_time_summary(), "error": run.error,
            "timeseries": twin.kpi_rows,
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
        tmp.replace(path)
        run.result_path = str(path)
        prune_files(out_dir, "run_*.json", self.settings.sim_keep_runs, keep={path})


def prune_files(directory: Path, pattern: str, keep_last: int, keep: set[Path] | None = None
                ) -> list[Path]:
    """Bounded retention: delete all but the ``keep_last`` newest files matching ``pattern``."""
    files = sorted(Path(directory).glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for f in files[keep_last:]:
        if keep and f in keep:
            continue
        try:
            f.unlink()
            removed.append(f)
        except OSError:
            pass
    return removed


def build_simulation_service(ctx: Any, event_bus: Any = None, incident_service: Any = None,
                             settings: Any = None, strategies: dict[str, EngineFactory] | None = None
                             ) -> SimulationServiceImpl:
    """Factory used by ``app/services/runtime.py``. ``settings`` (core Settings) is accepted for
    symmetry; the simulation reads its own ``TRANSITIQ_SIM_*`` settings."""
    sim_settings = settings if isinstance(settings, SimulationSettings) else SimulationSettings()
    service = SimulationServiceImpl(ctx, event_bus, incident_service, sim_settings, strategies)
    if sim_settings.sim_prewarm:
        service.prewarm()
    return service
