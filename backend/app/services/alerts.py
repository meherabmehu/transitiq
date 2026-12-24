"""Congestion alert service (F11; C1) over the replayed SYNTHETIC V2.1 history.

Implements ``AlertService`` (``app.domains.operations``).

Current state (kind ``current``, horizon 0) uses the OBSERVED speed ratio r = speed_kph / free_flow_speed_kph with
the Phase 1.6 levels and two-interval hysteresis of ``scripts/preprocessing/build_congestion_events.py``:
Watch r < 0.50, Warning r < 0.30, Critical r < 0.15; an event starts after 2 consecutive intervals at Warning or worse
and ends after 2 consecutive intervals with r >= 0.35. A missing observation leaves the state and run counters
unchanged (and makes the alert stale). Closed roads are reported as level ``closed``. Junction connectors are excluded.

Forecast warnings (kind ``forecast``) come from the prediction service at 5 / 15 / 30 min for roads not already in an
event: level from the predicted speed ratio (Warning < 0.30, Critical < 0.15). One alert per road (dedup): a current
alert wins over a forecast; among forecasts the most severe, then the shortest horizon. Alert ids are stable while
the condition persists. A forecast alert expires ``horizon`` minutes after it was last confirmed, a current alert
when its event ends.

``confidence`` is a heuristic score in [0, 1], NOT a calibrated probability: current alerts 1.0 for an observation of
age 0, 0.5 when the last observation is older; forecasts the share of the 90 % conformal interval that lies below
the threshold speed, times 0.5 when the prediction is a flagged fallback.

State (event state, alert registry, acknowledgements) is kept IN MEMORY per process: it is lost on restart and not
shared between workers. Acknowledging hides nothing: the alert stays listed with ``acknowledged = true``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.core.errors import AppError
from app.core.timeutils import STALE_AFTER_S
from app.domains.base import ServiceStatus
from app.domains.operations import ALERTS_INFO, AlertLevel, CongestionAlert

WATCH, WARNING, CRITICAL, EXIT = 0.50, 0.30, 0.15, 0.35
ENTER_N, EXIT_N = 2, 2
WARMUP_INTERVALS = 12
FORECAST_HORIZONS = (5, 15, 30)
LEVEL_ORDER = {AlertLevel.NORMAL: 0, AlertLevel.WATCH: 1, AlertLevel.WARNING: 2, AlertLevel.CRITICAL: 3, AlertLevel.CLOSED: 4}


def level_of_ratio(r: np.ndarray) -> np.ndarray:
    """0 normal, 1 watch, 2 warning, 3 critical; -1 where unknown."""
    lv = np.where(r < CRITICAL, 3, np.where(r < WARNING, 2, np.where(r < WATCH, 1, 0)))
    return np.where(np.isnan(r), -1, lv)


class HysteresisState:
    """Vectorised two-interval enter / exit state machine over all roads."""

    def __init__(self, n: int) -> None:
        self.on = np.zeros(n, bool)
        self.run_bad = np.zeros(n, np.int32)
        self.run_good = np.zeros(n, np.int32)
        self.start = np.full(n, -1, np.int64)

    def step(self, interval: int, ratio: np.ndarray, closed: np.ndarray) -> None:
        obs = ~np.isnan(ratio)
        bad = obs & (ratio < WARNING) & ~closed
        good = obs & (ratio >= EXIT) & ~closed
        self.run_bad = np.where(obs, np.where(bad, self.run_bad + 1, 0), self.run_bad)
        self.run_good = np.where(obs, np.where(good, self.run_good + 1, 0), self.run_good)
        enter = ~self.on & (self.run_bad >= ENTER_N)
        leave = self.on & (self.run_good >= EXIT_N)
        self.start = np.where(enter, interval - ENTER_N + 1, self.start)
        self.on = (self.on | enter) & ~leave
        self.start = np.where(self.on, self.start, -1)


@dataclass
class _Record:
    alert_id: str
    road_index: int
    kind: str
    level: AlertLevel
    horizon_min: int
    confidence: float
    first_interval: int
    last_interval: int
    expires_interval: int
    data_age_s: int
    source: str
    acknowledged: bool = False


class CongestionAlertService:
    info = ALERTS_INFO
    implementation = "phase2b-hysteresis+forecast"

    def __init__(self, ctx: Any, prediction_service: Any | None = None, horizons: tuple[int, ...] = FORECAST_HORIZONS) -> None:
        self.ctx = ctx
        self.prediction = prediction_service
        self.horizons = tuple(horizons)
        self._state = HysteresisState(ctx.n_edges)
        self._last: int | None = None
        self._age = np.zeros(ctx.n_edges, np.int64)
        self._records: dict[str, _Record] = {}
        self._acked: set[str] = set()
        self._lock = threading.RLock()
        self._connector: np.ndarray | None = None
        self.last_errors: list[str] = []

    # ---- status ------------------------------------------------------------------------------------------------
    def status(self) -> ServiceStatus:
        if not self.ctx.has_table("traffic_features"):
            return ServiceStatus.ERROR
        if self.prediction is None or getattr(self.prediction, "status", lambda: ServiceStatus.ERROR)() != ServiceStatus.AVAILABLE:
            return ServiceStatus.DEGRADED
        return ServiceStatus.AVAILABLE

    # ---- state update ------------------------------------------------------------------------------------------
    def _observe(self, interval: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        df = self.ctx.read_interval("traffic_features", interval,
                                    ["speed_ratio", "road_closed", "is_junction_connector", "observation_age_intervals"])
        if self._connector is None:
            self._connector = df["is_junction_connector"].to_numpy(bool)
        return (df["speed_ratio"].to_numpy(np.float64), df["road_closed"].to_numpy(np.float64) > 0,
                df["observation_age_intervals"].to_numpy(np.int64))

    def advance(self, interval: int) -> None:
        """Process intervals up to ``interval`` (warm-up of 1 h after a jump or on the first call)."""
        with self._lock:
            if self._last is not None and self._last == interval:
                return
            if self._last is None or not (0 < interval - self._last <= WARMUP_INTERVALS):
                self._state = HysteresisState(self.ctx.n_edges)
                self._records = {}   # acknowledgements (ids) survive; a recurring id stays acknowledged
                first = max(0, interval - WARMUP_INTERVALS)
            else:
                first = self._last + 1
            for t in range(first, interval + 1):
                ratio, closed, age = self._observe(t)
                self._state.step(t, ratio, closed)
                self._age = age
                self._closed = closed
                self._ratio = ratio
            self._last = interval
            self._refresh(interval)

    def _refresh(self, t: int) -> None:
        n = self.ctx.n_edges
        roads = self.ctx.road_ids
        live: dict[str, _Record] = {}
        conn = self._connector if self._connector is not None else np.zeros(n, bool)
        lv_now = level_of_ratio(self._ratio)
        for i in np.where((self._state.on | self._closed) & ~conn)[0]:
            if self._closed[i]:
                level, aid = AlertLevel.CLOSED, f"{roads[i]}:closed"
            else:
                level = AlertLevel.CRITICAL if lv_now[i] == 3 else AlertLevel.WARNING
                aid = f"{roads[i]}:event:{int(self._state.start[i])}"
            age_s = int(self._age[i]) * 300
            live[aid] = _Record(aid, int(i), "current", level, 0, 1.0 if self._age[i] == 0 else 0.5,
                                self._records[aid].first_interval if aid in self._records else t, t, t + 1, age_s,
                                "observed_speed_ratio")
        busy = {r.road_index for r in live.values()}
        if self.prediction is not None:
            best: dict[int, _Record] = {}
            for h in self.horizons:
                try:
                    arr = self.prediction.predict_interval(t, h)
                except AppError as exc:
                    self.last_errors = [f"forecast {h} min: {exc.code}"]
                    continue
                ffs = self._ffs()
                r = arr["speed"] / ffs
                lv = level_of_ratio(r)
                for i in np.where((lv >= 2) & ~conn)[0]:
                    if i in busy:
                        continue
                    level = AlertLevel.CRITICAL if lv[i] == 3 else AlertLevel.WARNING
                    thr = (CRITICAL if lv[i] == 3 else WARNING) * ffs[i]
                    lo, hi = arr["lower"][i], arr["upper"][i]
                    conf = float(np.clip((thr - lo) / (hi - lo), 0, 1)) if np.isfinite(lo) and np.isfinite(hi) and hi > lo else 0.5
                    src = str(arr["source"][i])
                    if src.startswith("fallback"):
                        conf *= 0.5
                    cand = _Record("", int(i), "forecast", level, h, round(conf, 3), t, t, t + h // 5,
                                   int(self._age[i]) * 300, src)
                    cur = best.get(i)
                    if cur is None or LEVEL_ORDER[level] > LEVEL_ORDER[cur.level]:
                        best[i] = cand
            for i, rec in best.items():
                prev = next((p for p in self._records.values() if p.kind == "forecast" and p.road_index == i), None)
                rec.alert_id = prev.alert_id if prev else f"{roads[i]}:forecast:{t}"
                rec.first_interval = prev.first_interval if prev else t
                live[rec.alert_id] = rec
        # keep unexpired forecasts that were not re-confirmed this interval
        for aid, rec in self._records.items():
            if aid not in live and rec.kind == "forecast" and rec.expires_interval >= t and rec.road_index not in busy \
                    and not any(x.road_index == rec.road_index for x in live.values()):
                live[aid] = rec
        for aid in live:
            live[aid].acknowledged = aid in self._acked
        self._records = live

    def _ffs(self) -> np.ndarray:
        if not hasattr(self, "_ffs_cache"):
            df = self.ctx.read_interval("traffic_features", 0, ["free_flow_speed_kph"])
            self._ffs_cache = df["free_flow_speed_kph"].to_numpy(np.float64)
        return self._ffs_cache

    # ---- API ---------------------------------------------------------------------------------------------------
    def _to_model(self, rec: _Record, t: int) -> CongestionAlert:
        issued = self.ctx.timestamp_of(rec.first_interval).to_pydatetime()
        expires = self.ctx.timestamp_of(min(rec.expires_interval, self.ctx.n_intervals - 1)).to_pydatetime()
        return CongestionAlert(alert_id=rec.alert_id, road_id=self.ctx.road_ids[rec.road_index], level=rec.level,
                               horizon_min=rec.horizon_min, confidence=rec.confidence, issued_at=issued, kind=rec.kind,
                               expires_at=expires, data_age_s=rec.data_age_s, stale=rec.data_age_s > STALE_AFTER_S,
                               acknowledged=rec.acknowledged, source=rec.source)

    def alerts_at(self, interval: int, min_level: AlertLevel | None = None) -> list[CongestionAlert]:
        self.advance(int(interval))
        floor = LEVEL_ORDER[min_level] if min_level else 0
        with self._lock:
            recs = sorted(self._records.values(), key=lambda r: (-LEVEL_ORDER[r.level], r.horizon_min, r.alert_id))
            return [self._to_model(r, interval) for r in recs if LEVEL_ORDER[r.level] >= floor]

    def active_alerts(self, min_level: AlertLevel | None) -> list[CongestionAlert]:
        return self.alerts_at(self.ctx.clock.current_interval(), min_level)

    def acknowledge(self, alert_id: str, actor: str) -> CongestionAlert:
        with self._lock:
            rec = self._records.get(alert_id)
            if rec is None:
                raise AppError(404, "UNKNOWN_ALERT", "alert not active", {"alert_id": alert_id})
            self._acked.add(alert_id)
            rec.acknowledged = True
            return self._to_model(rec, self._last or 0)

    # ---- offline evaluation helper -----------------------------------------------------------------------------
    def alert_matrix(self, start: int, end: int) -> dict[str, np.ndarray]:
        """Per interval in [start, end): alert flags per road (any kind) and current-event flags (sim order)."""
        any_alert = np.zeros((end - start, self.ctx.n_edges), bool)
        current = np.zeros_like(any_alert)
        for t in range(start, end):
            self.advance(t)
            for r in self._records.values():
                any_alert[t - start, r.road_index] = True
                if r.kind == "current" and r.level != AlertLevel.CLOSED:
                    current[t - start, r.road_index] = True
        return {"any": any_alert, "current": current}


def build_alert_service(ctx: Any, prediction_service: Any | None = None) -> CongestionAlertService:
    """Factory used by the app wiring (registry name ``alerts``)."""
    return CongestionAlertService(ctx, prediction_service)
