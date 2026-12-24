"""Traffic conditions service (F02, F16, C7): replay of the stored SYNTHETIC V2.1 history.

This is **historical synthetic replay**, not live Dhaka traffic and not an interactive
simulation: creating an incident changes routing weights immediately, but it cannot change
the stored traffic of later intervals (the simulation service does that).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from app.core.errors import AppError
from app.data.context import INTERVAL_MINUTES, DatasetContext
from app.domains.base import ServiceStatus
from app.domains.traffic import TRAFFIC_INFO, EdgeState, ObservationQuality, TrafficSnapshot
from app.services.state import TrafficState

#: Congestion level colours for the frontend (level from the dataset's five-class label).
CONGESTION_LEVELS = {
    -1: {"label": "unknown", "color": "#9e9e9e"},
    0: {"label": "free", "color": "#2e7d32"},
    1: {"label": "light", "color": "#9ccc65"},
    2: {"label": "moderate", "color": "#fbc02d"},
    3: {"label": "heavy/severe", "color": "#d32f2f"},
    4: {"label": "standstill", "color": "#6a1b9a"},
}


def _f(x: float) -> float | None:
    return None if x is None or not math.isfinite(float(x)) else round(float(x), 3)


class TrafficConditionsServiceImpl:
    info = TRAFFIC_INFO
    implementation = "v2.1-synthetic-replay"

    def __init__(self, ctx: DatasetContext, state: TrafficState) -> None:
        self.ctx, self.state = ctx, state

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE if self.ctx.has_table("historical_traffic") else ServiceStatus.ERROR

    def _provenance(self) -> dict[str, Any]:
        d = self.ctx.describe()
        return {"time_basis": "replay", "dataset_version": d["dataset_version"],
                "data_source": d["data_source"], "synthetic": True}

    def get_current(self, road_ids: list[str] | None, include_missing: bool,
                    interval: int | None = None) -> TrafficSnapshot:
        s = self.state.snapshot(interval)
        idx = self._indices(road_ids)
        edges = []
        for i in idx:
            q = s.quality[i]
            if q == "missing" and not include_missing:
                continue
            inc = s.incident_type[i] if s.dataset_incident[i] else None
            live = s.live_incidents.get(self.ctx.road_ids[i])
            if live:
                inc = ",".join(live.get("incident_ids", [])) or "live_incident"
            lvl = int(s.congestion_level[i])
            edges.append(EdgeState(
                road_id=self.ctx.road_ids[i], speed_kph=_f(s.speed_obs[i]), flow_vph=_f(s.flow_vph[i]),
                queue_veh=None, congestion_level=None if lvl < 0 else min(lvl, 4),
                travel_time_s=_f(s.tt_obs[i]), incident=None if inc is None else str(inc),
                closed=bool(s.closed[i]), quality=ObservationQuality(q),
                estimate_kph=_f(s.estimate_kph[i]) if q == "missing" else None,
                estimate_source=(s.estimate_source[i] or None) if q == "missing" else None,
                observation_age_intervals=int(s.age_intervals[i]),
                capacity_multiplier=_f(s.capacity_multiplier[i]) if s.capacity_multiplier[i] < 1 else None,
            ))
        return TrafficSnapshot(as_of=s.timestamp.to_pydatetime(), data_age_s=self.state.replay_age_s(),
                               stale=False, edges=edges, **self._provenance())

    def _indices(self, road_ids: list[str] | None) -> list[int]:
        if not road_ids:
            return list(range(self.ctx.n_edges))
        unknown = [r for r in road_ids if r not in self.ctx.sim_index]
        if unknown:
            raise AppError(404, "UNKNOWN_ROAD", "road_id not in the simulated network",
                           {"unknown": unknown[:10]})
        return [self.ctx.sim_index[r] for r in road_ids]

    # ---- additional views ----------------------------------------------------------------
    def summary(self, interval: int | None = None) -> dict[str, Any]:
        s = self.state.snapshot(interval)
        ns = self.ctx.table(str((self.ctx.synthetic_dir / "network_state.parquet").relative_to(self.ctx.repo_root)))
        row = ns.iloc[s.interval].to_dict() if len(ns) == self.ctx.n_intervals else {}
        keep = {k: _f(v) if isinstance(v, (int, float, np.floating, np.integer)) else str(v)
                for k, v in row.items() if not str(k).startswith("true_")}
        levels = {CONGESTION_LEVELS[k]["label"]: int((s.congestion_level == k).sum()) for k in CONGESTION_LEVELS}
        return {"as_of": s.timestamp.isoformat(), "interval": s.interval, **self._provenance(),
                "edges": s.summary(), "congestion_level_counts": levels,
                "network_state": keep, "congestion_legend": CONGESTION_LEVELS}

    def history(self, road_id: str, hours: int = 6, end_interval: int | None = None) -> dict[str, Any]:
        i = self._indices([road_id])[0]
        end = (self.ctx.clock.current_interval() if end_interval is None else end_interval) + 1
        start = max(0, end - hours * 60 // INTERVAL_MINUTES)
        cols = ["avg_speed_kph", "flow_vph", "travel_time_sec", "congestion_level", "data_quality_flag"]
        df = self.ctx.read_range("historical_traffic", start, end, cols, sim_indices=[i])
        pts = [{"timestamp": r["timestamp"].isoformat(), "speed_kph": _f(r["avg_speed_kph"]),
                "flow_vph": _f(r["flow_vph"]), "travel_time_s": _f(r["travel_time_sec"]),
                "congestion_level": int(r["congestion_level"]) if r["data_quality_flag"] == "ok" else None,
                "quality": "ok" if r["data_quality_flag"] == "ok" else "missing"}
               for r in df.to_dict("records")]
        return {"road_id": road_id, "points": pts, **self._provenance()}

    def replay_clock(self) -> dict[str, Any]:
        c = self.ctx.clock
        i = c.current_interval()
        return {"interval": i, "replay_time": self.ctx.timestamp_of(i).isoformat(), "speed": c.speed,
                "history_start": self.ctx.timestamp_of(0).isoformat(),
                "history_end": self.ctx.timestamp_of(self.ctx.n_intervals - 1).isoformat(),
                "time_basis": "replay", "note": "replayed SYNTHETIC history; not live Dhaka traffic"}
