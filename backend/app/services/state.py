"""Current traffic state for routing and the traffic API, from the replayed V2.1 history.

Only **observed (operational)** columns are read: sensor-layer speed, flow, travel time,
congestion class, quality flag, observation age, and context flags. Simulator ground truth
(``true_*``, queues, v/c) is never read here.

Missing or invalid observations are never turned into free-flowing traffic silently.
Fallback order for an edge without a valid observation in the current interval:

1. ``history``: the same-slot historical speed of earlier days (``speed_hist_same_slot``,
   an operational feature), flagged ``estimate_source = "history"``;
2. ``persistence``: the last valid observation within 6 intervals (30 min);
3. for routing weights only: the free-flow time, flagged ``free_flow_assumption`` — the
   traffic API reports such an edge as missing with no estimate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from app.data.context import INTERVAL_MINUTES, DatasetContext

OBSERVED_COLUMNS = ["avg_speed_kph", "flow_vph", "travel_time_sec", "congestion_level",
                    "congestion_class", "data_quality_flag", "observation_age_intervals",
                    "incident_active", "incident_type", "road_closed"]
PERSISTENCE_LOOKBACK = 6
MAX_INCIDENT_SLOWDOWN = 5.0


@dataclass
class StateSnapshot:
    interval: int
    timestamp: pd.Timestamp
    speed_obs: np.ndarray          # km/h, NaN = missing
    flow_vph: np.ndarray
    tt_obs: np.ndarray             # s, NaN = missing
    congestion_level: np.ndarray   # int, -1 = unknown
    congestion_class: np.ndarray
    quality: np.ndarray            # "ok" | "missing" | "stale"
    age_intervals: np.ndarray
    dataset_incident: np.ndarray   # bool (synthetic incidents of the generation run)
    incident_type: np.ndarray
    closed: np.ndarray             # bool: dataset closures OR live incident closures
    capacity_multiplier: np.ndarray
    estimate_kph: np.ndarray       # NaN = no estimate
    estimate_source: np.ndarray    # "" | "history" | "persistence"
    tt_route: np.ndarray           # routing weight (s); inf on closed edges
    tt_route_source: np.ndarray    # "observed" | "history" | "persistence" | "free_flow_assumption" | "closed"
    live_incidents: dict

    def summary(self) -> dict:
        valid = self.quality == "ok"
        lvl = self.congestion_level
        return {
            "edges": int(len(self.quality)), "observed": int(valid.sum()),
            "missing": int((self.quality == "missing").sum()), "stale": int((self.quality == "stale").sum()),
            "closed": int(self.closed.sum()),
            "congested_edges": int((lvl >= 2).sum()),
            "mean_observed_speed_kph": float(np.nanmean(self.speed_obs)) if valid.any() else None,
            "routing_weight_sources": {k: int(v) for k, v in zip(*np.unique(self.tt_route_source, return_counts=True))},
        }


class TrafficState:
    def __init__(self, ctx: DatasetContext, length_m: np.ndarray, tff_s: np.ndarray,
                 incident_effects: Callable[[int], dict] | None = None) -> None:
        self.ctx = ctx
        self.length_m = length_m
        self.tff_s = tff_s
        self.incident_effects = incident_effects
        self._cache: dict[int, StateSnapshot] = {}

    def snapshot(self, interval: int | None = None) -> StateSnapshot:
        i = self.ctx.clock.current_interval() if interval is None else int(interval)
        live = self.incident_effects(i) if self.incident_effects else {}
        key_live = tuple(sorted((k, v.get("closed"), v.get("capacity_multiplier")) for k, v in live.items()))
        cached = self._cache.get(i)
        if cached is not None and cached.live_incidents.get("_key") == key_live:
            return cached
        h = self.ctx.read_interval("historical_traffic", i, OBSERVED_COLUMNS)
        n = len(h)
        speed = h["avg_speed_kph"].to_numpy(float)
        tt = h["travel_time_sec"].to_numpy(float)
        flag = h["data_quality_flag"].astype(str).to_numpy()
        age = h["observation_age_intervals"].to_numpy(int)
        bad = ~np.isfinite(speed) | (speed < 0) | ~np.isfinite(tt) | (tt <= 0) | (flag != "ok")
        speed = np.where(bad, np.nan, speed)
        tt = np.where(bad, np.nan, tt)
        quality = np.where(bad, "missing", np.where(age > 0, "stale", "ok"))

        est = np.full(n, np.nan)
        src = np.full(n, "", dtype=object)
        if bad.any() and self.ctx.has_table("traffic_features"):
            f = self.ctx.read_interval("traffic_features", i, ["speed_hist_same_slot"])
            hist = f["speed_hist_same_slot"].to_numpy(float)
            ok = bad & np.isfinite(hist) & (hist > 0)
            est[ok], src[ok] = hist[ok], "history"
        need = bad & ~np.isfinite(est)
        if need.any() and i > 0:
            lo = max(0, i - PERSISTENCE_LOOKBACK)
            past = self.ctx.read_range("historical_traffic", lo, i, ["avg_speed_kph", "data_quality_flag"],
                                       sim_indices=list(np.flatnonzero(need)))
            for e in np.flatnonzero(need):
                rows = past[(past["road_id"] == self.ctx.road_ids[e]) & (past["data_quality_flag"] == "ok")]
                if len(rows):
                    est[e], src[e] = float(rows["avg_speed_kph"].iloc[-1]), "persistence"

        closed = h["road_closed"].to_numpy(bool).copy()
        capm = np.ones(n)
        for rid, eff in live.items():
            e = self.ctx.sim_index.get(rid)
            if e is None:
                continue
            if eff.get("closed"):
                closed[e] = True
            capm[e] = min(capm[e], float(eff.get("capacity_multiplier", 1.0)))

        tt_route = tt.copy()
        tsrc = np.where(np.isfinite(tt), "observed", "").astype(object)
        has_est = ~np.isfinite(tt_route) & np.isfinite(est)
        tt_route[has_est] = self.length_m[has_est] / np.maximum(est[has_est], 0.5) * 3.6
        tsrc[has_est] = src[has_est]
        ff = ~np.isfinite(tt_route)
        tt_route[ff] = self.tff_s[ff]
        tsrc[ff] = "free_flow_assumption"
        tt_route = np.maximum(tt_route, self.tff_s)
        slow = np.where(capm < 1.0, np.minimum(1.0 / np.maximum(capm, 1e-6), MAX_INCIDENT_SLOWDOWN), 1.0)
        tt_route = tt_route * slow
        tt_route[closed] = np.inf
        tsrc[closed] = "closed"

        lvl = h["congestion_level"].astype("float").fillna(-1).to_numpy()
        lvl = np.where(bad, -1, lvl.astype(int))
        snap = StateSnapshot(
            interval=i, timestamp=self.ctx.timestamp_of(i), speed_obs=speed,
            flow_vph=np.where(bad, np.nan, h["flow_vph"].to_numpy(float)), tt_obs=tt,
            congestion_level=lvl, congestion_class=h["congestion_class"].astype(str).to_numpy(),
            quality=quality, age_intervals=age, dataset_incident=h["incident_active"].to_numpy(bool),
            incident_type=h["incident_type"].astype(object).where(h["incident_active"], None).to_numpy(),
            closed=closed, capacity_multiplier=capm, estimate_kph=est, estimate_source=src,
            tt_route=tt_route, tt_route_source=tsrc, live_incidents={"_key": key_live, **live},
        )
        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[i] = snap
        return snap

    def replay_age_s(self) -> int:
        """Seconds of replay time since the start of the current interval (0..299)."""
        import time as _t

        clock = self.ctx.clock
        with clock._lock:
            elapsed = (_t.monotonic() - clock._anchor_wall) * clock.speed
            frac = (clock._anchor_interval * INTERVAL_MINUTES * 60 + elapsed) % (INTERVAL_MINUTES * 60)
        return int(frac)
