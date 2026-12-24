"""Demand analysis (F15, C4), network analytics (F20) and evaluation results (F12, F20).

All numbers come from stored dataset tables, stored simulation runs or measured experiment
result files. Synthetic OD demand is labelled synthetic: it is a model of demand between
simulation zones, not measured Dhaka travel demand. Nothing is computed for runs that do
not exist (404) and no placeholder result is ever returned.
"""

from __future__ import annotations

import json
import math
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.core.errors import AppError
from app.data.context import INTERVALS_PER_DAY, DatasetContext
from app.domains.analytics import (
    ANALYTICS_INFO,
    DEMAND_INFO,
    EVALUATION_INFO,
    AnalyticsResult,
    DemandSummary,
    EvaluationResult,
    ExperimentCreate,
    ExperimentStatus,
)
from app.domains.base import ServiceStatus
from app.routing.graph import RoutingGraph

RESULTS_DIR = Path("experiments/phase2b/results")
ML_RESULTS_DIR = Path("ml/evaluation/results")


def _num(v: Any) -> Any:
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return None if not math.isfinite(float(v)) else round(float(v), 4)
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    return v


class DemandAnalysisServiceImpl:
    info = DEMAND_INFO
    implementation = "synthetic OD demand tables (V2.1)"

    def __init__(self, ctx: DatasetContext) -> None:
        self.ctx = ctx

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    @cached_property
    def od(self) -> pd.DataFrame:
        rel = str((self.ctx.synthetic_dir / "od_demand.parquet").relative_to(self.ctx.repo_root))
        return self.ctx.table(rel, ["timestamp", "origin_zone", "destination_zone", "expected_trips", "realized_trips"])

    @cached_property
    def zones(self) -> pd.DataFrame:
        rel = str((self.ctx.synthetic_dir / "demand_zones.parquet").relative_to(self.ctx.repo_root))
        return self.ctx.table(rel)

    def _window(self, window: str) -> tuple[pd.Timestamp, pd.Timestamp]:
        now = self.ctx.timestamp_of(self.ctx.clock.current_interval())
        if window == "hour":
            start = now.floor("h")
            return start, start + pd.Timedelta(hours=1)
        if window == "day":
            start = now.normalize()
            return start, start + pd.Timedelta(days=1)
        end = now.normalize() + pd.Timedelta(days=1)
        return end - pd.Timedelta(days=7), end

    def summary(self, window: str, zone_id: str | None) -> DemandSummary:
        if zone_id is not None and zone_id not in set(self.zones["zone_id"]):
            raise AppError(404, "NOT_FOUND", "unknown zone", {"zone_id": zone_id})
        start, end = self._window(window)
        od = self.od
        w = od[(od["timestamp"] >= start) & (od["timestamp"] < end)]
        if zone_id:
            w = w[(w["origin_zone"] == zone_id) | (w["destination_zone"] == zone_id)]
        prod = w.groupby("origin_zone")["realized_trips"].sum()
        attr = w.groupby("destination_zone")["realized_trips"].sum()
        z = self.zones.set_index("zone_id")
        zones = [{"zone_id": zid, "zone_type": z.at[zid, "zone_type"], "lat": _num(z.at[zid, "lat"]),
                  "lon": _num(z.at[zid, "lon"]), "trips_produced": _num(float(prod.get(zid, 0.0))),
                  "trips_attracted": _num(float(attr.get(zid, 0.0)))} for zid in z.index]
        pairs = (w.groupby(["origin_zone", "destination_zone"], as_index=False)[["expected_trips", "realized_trips"]]
                 .sum().nlargest(20, "realized_trips"))
        top = [{k: _num(v) for k, v in r.items()} for r in pairs.to_dict("records")]
        return DemandSummary(window=f"{window}: {start.isoformat()} to {end.isoformat()} (replay time)",
                             zones=zones, top_od_pairs=top, synthetic=True)

    def profile(self, zone_id: str | None = None) -> dict[str, Any]:
        od = self.od
        if zone_id:
            od = od[(od["origin_zone"] == zone_id) | (od["destination_zone"] == zone_id)]
        ts = od["timestamp"]
        g = od.assign(hour=ts.dt.hour, weekend=ts.dt.day_of_week.isin([4, 5])).groupby(["weekend", "hour"])["realized_trips"].sum()
        days = od["timestamp"].dt.normalize().nunique()
        we_days = int(od["timestamp"].dt.normalize().drop_duplicates().dt.day_of_week.isin([4, 5]).sum())
        out = {"weekday": [], "weekend": []}
        for (we, h), v in g.items():
            n = we_days if we else days - we_days
            out["weekend" if we else "weekday"].append({"hour": int(h), "mean_trips_per_day": _num(v / max(n, 1))})
        peak = max(out["weekday"], key=lambda x: x["mean_trips_per_day"] or 0) if out["weekday"] else None
        return {"zone_id": zone_id, "profiles": out, "weekday_peak_hour": peak, "days": int(days),
                "weekend_days_definition": "Friday and Saturday", "synthetic": True}

    def od_matrix(self, window: str) -> dict[str, Any]:
        start, end = self._window(window)
        od = self.od
        w = od[(od["timestamp"] >= start) & (od["timestamp"] < end)]
        m = w.pivot_table(index="origin_zone", columns="destination_zone", values="realized_trips", aggfunc="sum", fill_value=0)
        return {"window": window, "start": start.isoformat(), "end": end.isoformat(),
                "zones": [str(z) for z in m.index], "destinations": [str(z) for z in m.columns],
                "matrix": [[_num(float(x)) for x in row] for row in m.to_numpy()], "synthetic": True}

    def events(self) -> dict[str, Any]:
        rel = str((self.ctx.synthetic_dir / "demand_events.parquet").relative_to(self.ctx.repo_root))
        ev = self.ctx.table(rel)
        return {"events": [{k: _num(v) for k, v in r.items()} for r in ev.to_dict("records")],
                "note": "synthetic demand events of the generation run (special events, surges)"}


class AnalyticsServiceImpl:
    info = ANALYTICS_INFO
    implementation = "stored dataset tables and simulation runs"

    def __init__(self, ctx: DatasetContext, graph: RoutingGraph, runtime: Any) -> None:
        self.ctx, self.graph, self.runtime = ctx, graph, runtime

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    @cached_property
    def network_state(self) -> pd.DataFrame:
        rel = str((self.ctx.synthetic_dir / "network_state.parquet").relative_to(self.ctx.repo_root))
        return self.ctx.table(rel)

    def run_metrics(self, run_id: str, metrics: list[str] | None, window: str | None) -> AnalyticsResult:
        if run_id in ("replay", self.ctx.version):
            ns = self.network_state
            cols = [c for c in ns.columns if not c.startswith("true_") and c != "timestamp"]
            if metrics:
                bad = [m for m in metrics if m not in cols]
                if bad:
                    raise AppError(422, "VALIDATION_ERROR", "unknown metric", {"unknown": bad, "available": cols})
                cols = metrics
            i = self.ctx.clock.current_interval()
            n = {"hour": 12, "day": INTERVALS_PER_DAY}.get(window or "day", INTERVALS_PER_DAY)
            sub = ns.iloc[max(0, i - n + 1): i + 1]
            series = [{"timestamp": t.isoformat(), **{c: _num(r[c]) for c in cols}}
                      for t, r in zip(sub["timestamp"], sub.to_dict("records"))]
            agg = {c: {"mean": _num(sub[c].mean()), "max": _num(sub[c].max())}
                   for c in cols if pd.api.types.is_numeric_dtype(sub[c])}
            return AnalyticsResult(run_id=run_id, metrics=agg, series=series)
        runs_dir = self.ctx.repo_root / "backend" / "var" / "runs"
        path = runs_dir / f"{run_id}.json"
        if not path.is_file():
            raise AppError(404, "NOT_FOUND", "unknown run", {"run_id": run_id,
                           "hint": "use 'replay' for the stored V2.1 history or a simulation run id"})
        data = json.loads(path.read_text(encoding="utf-8"))
        m = data.get("metrics") or data.get("summary") or {}
        if metrics:
            m = {k: v for k, v in m.items() if k in metrics}
        return AnalyticsResult(run_id=run_id, metrics=m, series=data.get("series", [])[:2000])

    def congestion(self) -> dict[str, Any]:
        ev = self.ctx.table("datasets/derived/congestion_events.parquet")
        by_period = ev.groupby("peak_period").agg(events=("event_id", "count"),
                                                  mean_duration_min=("duration_minutes", "mean")).reset_index()
        top = ev.groupby("road_id").agg(events=("event_id", "count"), total_min=("duration_minutes", "sum")) \
            .nlargest(15, "total_min").reset_index()
        return {"events": len(ev), "incident_associated": int(ev["incident_associated"].sum()),
                "by_period": [{k: _num(v) for k, v in r.items()} for r in by_period.to_dict("records")],
                "top_roads": [{k: _num(v) for k, v in r.items()} for r in top.to_dict("records")],
                "definition": "two-interval enter/exit rule on the observed congestion class (datasets/derived)",
                "synthetic": True}

    def bottlenecks(self, period: str | None = None, limit: int = 20, entity: str = "road") -> dict[str, Any]:
        b = self.ctx.table("datasets/derived/bottlenecks.parquet")
        b = b[b["period"] == (period or "train_only")]
        b = b[b["entity_type"] == entity]
        top = b.nlargest(limit, "bottleneck_score")
        cols = ["road_id", "cluster_id", "entity_type", "period", "bottleneck_score", "mean_utilization", "p95_utilization",
                "persistent_queue_share", "mean_delay_sec", "standstill_share", "control_type", "note"]
        cols = [c for c in cols if c in top.columns]
        return {"bottlenecks": [{k: _num(v) for k, v in r.items()} for r in top[cols].to_dict("records")],
                "periods": sorted(set(self.ctx.table("datasets/derived/bottlenecks.parquet")["period"].astype(str))),
                "note": "computed on training days from simulator state (analysis only, not an ML input)",
                "synthetic": True}

    def network_health(self) -> dict[str, Any]:
        st = self.runtime.state
        i = self.ctx.clock.current_interval()
        now = st.snapshot(i).summary()
        trend = []
        for k in range(max(0, i - 11), i + 1):
            s = st.snapshot(k)
            trend.append({"timestamp": s.timestamp.isoformat(), "congested_edges": int((s.congestion_level >= 2).sum()),
                          "observed": int((s.quality == "ok").sum()),
                          "mean_speed_kph": _num(float(np.nanmean(s.speed_obs)))})
        services = {k: getattr(v, "implementation", type(v).__name__) for k, v in self.runtime.services.items()}
        return {"as_of": self.ctx.timestamp_of(i).isoformat(), "time_basis": "replay", "current": now,
                "trend_last_hour": trend, "services": services, "optional_service_errors": self.runtime.errors,
                "dataset_verification": (self.runtime.verification or {}).get("status")}


class EvaluationServiceImpl:
    """Measured experiment results from result files (never computed on request)."""

    info = EVALUATION_INFO
    implementation = "result files (experiments/phase2b/results, ml/evaluation/results)"

    def __init__(self, ctx: DatasetContext) -> None:
        self.ctx = ctx

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE if (self.ctx.repo_root / RESULTS_DIR / "evaluation_summary.json").is_file() \
            else ServiceStatus.DEGRADED

    def results(self, scenario_id: str | None, strategy: str | None) -> list[EvaluationResult]:
        path = self.ctx.repo_root / RESULTS_DIR / "evaluation_summary.json"
        if not path.is_file():
            raise AppError(503, "RESULTS_UNAVAILABLE", "no measured experiment results are stored yet",
                           {"expected": str(RESULTS_DIR / "evaluation_summary.json")})
        rows = json.loads(path.read_text(encoding="utf-8"))
        rows = rows["results"] if isinstance(rows, dict) else rows
        out = []
        for r in rows:
            if scenario_id and r.get("scenario_id") != scenario_id:
                continue
            if strategy and r.get("strategy") != strategy:
                continue
            try:
                out.append(EvaluationResult(scenario_id=str(r["scenario_id"]), strategy=str(r["strategy"]),
                                            metric=str(r["metric"]), mean=float(r["mean"]), sd=float(r.get("sd") or 0.0),
                                            n_seeds=int(r.get("n_seeds") or 1), ci95=[float(x) for x in (r.get("ci95") or [r["mean"], r["mean"]])]))
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def artifacts(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for d in (RESULTS_DIR, ML_RESULTS_DIR):
            p = self.ctx.repo_root / d
            out[d.as_posix()] = sorted(x.name for x in p.iterdir() if x.is_file()) if p.is_dir() else []
        return out

    def artifact(self, folder: str, name: str) -> Any:
        base = {"experiments": RESULTS_DIR, "ml": ML_RESULTS_DIR}.get(folder)
        if base is None or "/" in name or "\\" in name or ".." in name or not name.endswith(".json"):
            raise AppError(422, "VALIDATION_ERROR", "invalid artifact", {"folder": folder, "name": name})
        p = self.ctx.repo_root / base / name
        if not p.is_file():
            raise AppError(404, "NOT_FOUND", "unknown artifact", {"name": name})
        if p.stat().st_size > 5_000_000:
            raise AppError(422, "VALIDATION_ERROR", "artifact too large for the API", {"name": name})
        return json.loads(p.read_text(encoding="utf-8"))

    def submit(self, request: ExperimentCreate, actor: str) -> ExperimentStatus:
        from app.core.errors import ServiceNotImplementedError

        raise ServiceNotImplementedError(self.info.name, "experiments run from the CLI "
                                         "(experiments/phase2b/README.md); the API serves stored results", "submit")

    def get(self, experiment_id: str) -> ExperimentStatus:
        from app.core.errors import ServiceNotImplementedError

        raise ServiceNotImplementedError(self.info.name, "experiments run from the CLI", "get")


def build_analytics_services(ctx: DatasetContext, graph: RoutingGraph, runtime: Any) -> list[Any]:
    return [DemandAnalysisServiceImpl(ctx), AnalyticsServiceImpl(ctx, graph, runtime), EvaluationServiceImpl(ctx)]
