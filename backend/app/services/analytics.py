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
HARDENING_RESULTS_DIR = Path("experiments/phase2b/hardening/results")
ENGINEERING_RESULTS_DIR = Path("backend/docs/results")
# API folder name -> repository folder (read-only, stored results only)
ARTIFACT_FOLDERS = {"experiments": RESULTS_DIR, "ml": ML_RESULTS_DIR,
                    "hardening": HARDENING_RESULTS_DIR, "engineering": ENGINEERING_RESULTS_DIR}
CSV_MAX_ROWS = 5000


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


    def _zone_xy(self) -> dict[str, tuple[float, float]]:
        z = self.zones
        return {str(r.zone_id): (float(r.lat), float(r.lon)) for r in z.itertuples()}

    @staticmethod
    def _bearing(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, str]:
        lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
        y = math.sin(lon2 - lon1) * math.cos(lat2)
        x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
        deg = (math.degrees(math.atan2(y, x)) + 360) % 360
        return deg, ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((deg + 22.5) // 45) % 8]

    def corridors(self, top: int = 20) -> dict[str, Any]:
        """Top origin-destination corridors over the whole synthetic history (mean trips per day)."""
        od = self.od
        days = max(1, od["timestamp"].dt.normalize().nunique())
        g = od[od["origin_zone"] != od["destination_zone"]].groupby(["origin_zone", "destination_zone"])["realized_trips"].sum()
        total = float(g.sum()) or 1.0
        xy = self._zone_xy()
        rows = []
        for (o, d), v in g.nlargest(top).items():
            a, b = xy.get(str(o)), xy.get(str(d))
            dist = bear = None
            if a and b:
                dist = 6371.0 * 2 * math.asin(math.sqrt(math.sin(math.radians(b[0] - a[0]) / 2) ** 2 + math.cos(
                    math.radians(a[0])) * math.cos(math.radians(b[0])) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2))
                bear = self._bearing(a, b)
            rows.append({"origin_zone": str(o), "destination_zone": str(d), "mean_trips_per_day": _num(float(v) / days),
                         "share_of_trips": _num(float(v) / total), "straight_line_km": _num(dist),
                         "direction": bear[1] if bear else None})
        return {"corridors": rows, "days": int(days), "basis": "realized_trips, inter-zonal only", "synthetic": True,
                "note": "synthetic OD demand between simulation zones; assumed demand pattern, not measured travel"}

    def directional(self) -> dict[str, Any]:
        """Per zone: trips produced vs attracted in the morning (07-10) and evening (16-19) peaks."""
        od = self.od
        h = od["timestamp"].dt.hour
        days = max(1, od["timestamp"].dt.normalize().nunique())
        out = []
        for name, mask in (("am_peak_07_10", (h >= 7) & (h < 10)), ("pm_peak_16_19", (h >= 16) & (h < 19)),
                           ("all_day", h >= 0)):
            w = od[mask]
            prod = w.groupby("origin_zone")["realized_trips"].sum() / days
            attr = w.groupby("destination_zone")["realized_trips"].sum() / days
            for zid in sorted(set(prod.index) | set(attr.index)):
                p_, a_ = float(prod.get(zid, 0.0)), float(attr.get(zid, 0.0))
                out.append({"period": name, "zone_id": str(zid), "produced_per_day": _num(p_), "attracted_per_day": _num(a_),
                            "net_outbound_per_day": _num(p_ - a_),
                            "outbound_share": _num(p_ / (p_ + a_)) if p_ + a_ > 0 else None})
        return {"zones": out, "days": int(days), "definition": "outbound_share = produced / (produced + attracted)",
                "synthetic": True}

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

    def utilization(self, interval: int | None = None, limit: int = 20) -> dict[str, Any]:
        """Observed flow over effective capacity per road at one replay interval (demand vs capacity)."""
        i = self.ctx.clock.current_interval() if interval is None else int(interval)
        if not 0 <= i < self.ctx.n_intervals:
            raise AppError(422, "OUT_OF_RANGE", "interval outside the stored history", {"interval": i})
        df = self.ctx.read_interval("historical_traffic", i, ["road_id", "flow_vph", "effective_capacity_vph",
                                                               "capacity_vph", "data_quality_flag", "length_m"])
        ok = df["data_quality_flag"] == "ok"
        vc = (df["flow_vph"] / df["effective_capacity_vph"].replace(0, np.nan)).where(ok)
        bins = [0, 0.25, 0.5, 0.75, 0.9, 1.0, np.inf]
        hist = pd.cut(vc.dropna(), bins, right=False).value_counts().sort_index()
        top = df.assign(vc=vc).dropna(subset=["vc"]).nlargest(limit, "vc")
        veh_km = float((df["flow_vph"].where(ok, 0) * df["length_m"] / 1000.0).sum() / 12.0)
        return {"interval": i, "timestamp": self.ctx.timestamp_of(i).isoformat(), "time_basis": "replay",
                "observed_roads": int(ok.sum()), "mean_utilization": _num(float(vc.mean())),
                "p95_utilization": _num(float(vc.quantile(0.95))) if vc.notna().any() else None,
                "histogram": [{"bin": f"[{iv.left}, {iv.right})", "roads": int(n)} for iv, n in hist.items()],
                "hotspots": [{"road_id": r.road_id, "utilization": _num(r.vc), "flow_vph": _num(r.flow_vph),
                              "effective_capacity_vph": _num(r.effective_capacity_vph)} for r in top.itertuples()],
                "utilization": [_num(x) for x in vc.tolist()], "veh_km_this_interval": _num(veh_km),
                "definition": "observed flow_vph / effective_capacity_vph (capacity after incidents and rain); "
                              "missing observations are null; a saturated road can show utilization below 1 while its queue grows",
                "synthetic": True}

    def incident_impact(self) -> dict[str, Any]:
        """Speed on the incident road during each synthetic dataset incident vs the same road at the
        same time of day on days without an incident on it (median)."""
        cache = getattr(self, "_incident_impact", None)
        if cache is not None:
            return cache
        import pyarrow.parquet as pq

        path = self.ctx.synthetic_dir / "historical_traffic.parquet"
        if not path.is_file():
            from app.data.context import DatasetUnavailableError

            raise DatasetUnavailableError("historical_traffic", path)
        tab = pq.read_table(path, columns=["avg_speed_kph", "incident_active", "data_quality_flag"])
        n = self.ctx.n_edges
        speed = tab.column("avg_speed_kph").to_numpy(zero_copy_only=False).astype(float).reshape(-1, n)
        inc = tab.column("incident_active").to_numpy(zero_copy_only=False).astype(bool).reshape(-1, n)
        ok = (tab.column("data_quality_flag").to_numpy(zero_copy_only=False) == "ok").reshape(-1, n)
        speed[~ok] = np.nan
        ipd = INTERVALS_PER_DAY
        incidents = self.ctx.table(str((self.ctx.synthetic_dir / "incidents.parquet").relative_to(self.ctx.repo_root)))
        def change(e: int, t0: int, t1: int) -> tuple[float, float, float]:
            during = speed[t0:t1 + 1, e]
            base = []
            for sl in np.arange(t0, t1 + 1) % ipd:
                col = np.where(inc[sl::ipd, e], np.nan, speed[sl::ipd, e])
                base.append(np.nanmedian(col) if np.isfinite(col).any() else np.nan)
            base = np.asarray(base, float)
            d = during - base
            f = (lambda x: float(np.nanmean(x)) if np.isfinite(x).any() else float("nan"))
            return f(during), f(base), f(d)

        rows = []
        for r in incidents.to_dict("records"):
            e = int(r["sim_edge_index"])
            t0 = self.ctx.interval_of(pd.Timestamp(r["start_time"]))
            t1 = min(self.ctx.interval_of(pd.Timestamp(r["end_time"])), speed.shape[0] - 1)
            if t1 < t0:
                continue
            dur, base, d = change(e, t0, t1)
            closed = bool(r["road_closed"])
            feeders = [] if self.graph is None else [int(x) for x in self.graph.in_edges.get(int(self.graph.source[e]), [])
                                                     if int(x) != e]
            up = [change(f, t0, t1)[2] for f in feeders]
            up = [x for x in up if math.isfinite(x)]
            rows.append({"incident_id": r["incident_id"], "road_id": r["road_id"], "incident_type": r["incident_type"],
                         "duration_min": _num(r["duration_min"]), "capacity_multiplier": _num(r["capacity_multiplier"]),
                         "road_closed": closed,
                         "mean_speed_during_kph": None if closed else _num(dur),
                         "baseline_speed_kph": _num(base),
                         "mean_speed_change_kph": None if closed else _num(d),
                         "upstream_roads": len(feeders),
                         "upstream_mean_speed_change_kph": _num(float(np.mean(up))) if up else None,
                         "upstream_min_speed_change_kph": _num(float(np.min(up))) if up else None})
        df = pd.DataFrame(rows)
        by_type = (df.groupby("incident_type").agg(incidents=("incident_id", "count"),
                                                    mean_speed_change_kph=("mean_speed_change_kph", "mean"),
                                                    upstream_mean_speed_change_kph=("upstream_mean_speed_change_kph", "mean"),
                                                    mean_duration_min=("duration_min", "mean")).reset_index()
                   if len(df) else pd.DataFrame())
        out = {"incidents": rows, "by_type": [{k: _num(v) for k, v in x.items()} for x in by_type.to_dict("records")],
               "definition": "observed speed during the incident minus the median observed speed of the same road "
                             "and time slot on days without an incident on that road; upstream = the roads feeding "
                             "the incident road (where its queue spills back)",
               "closure_note": "on a closed road the observed speed rises toward free flow because the road empties, so "
                               "the on-road speed change is not reported for closures; use the upstream change",
               "note": "synthetic incidents of the generation run; observed (noisy, possibly missing) speeds",
               "synthetic": True}
        self._incident_impact = out
        return out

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
                "live_incidents_error": getattr(self.runtime, "incident_status", {}).get("error"),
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

    def compare(self, metric: str, scenario_ids: list[str] | None = None) -> dict[str, Any]:
        """Strategy x scenario matrix of one metric from the stored evaluation summary."""
        rows = [r for r in self.results(None, None) if r.metric == metric
                and (not scenario_ids or r.scenario_id in scenario_ids)]
        if not rows:
            metrics = sorted({r.metric for r in self.results(None, None)})
            raise AppError(404, "NOT_FOUND", "no stored results for this metric", {"metric": metric, "available": metrics})
        scen = sorted({r.scenario_id for r in rows})
        strat = sorted({r.strategy for r in rows})
        cell = {(r.scenario_id, r.strategy): r for r in rows}
        return {"metric": metric, "scenarios": scen, "strategies": strat,
                "cells": [{"scenario_id": sc, "strategy": st, "mean": cell[(sc, st)].mean, "sd": cell[(sc, st)].sd,
                           "n_seeds": cell[(sc, st)].n_seeds, "ci95": cell[(sc, st)].ci95}
                          for sc in scen for st in strat if (sc, st) in cell],
                "source": (RESULTS_DIR / "evaluation_summary.json").as_posix(), "result_type": "simulation",
                "synthetic": True}

    def artifacts(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for d in ARTIFACT_FOLDERS.values():
            p = self.ctx.repo_root / d
            out[d.as_posix()] = sorted(x.name for x in p.iterdir() if x.is_file()) if p.is_dir() else []
        return out

    def artifact(self, folder: str, name: str) -> Any:
        base = ARTIFACT_FOLDERS.get(folder)
        if base is None or "/" in name or "\\" in name or ".." in name or not name.endswith((".json", ".csv")):
            raise AppError(422, "VALIDATION_ERROR", "invalid artifact", {"folder": folder, "name": name})
        p = self.ctx.repo_root / base / name
        if not p.is_file():
            raise AppError(404, "NOT_FOUND", "unknown artifact", {"name": name})
        if p.stat().st_size > 5_000_000:
            raise AppError(422, "VALIDATION_ERROR", "artifact too large for the API", {"name": name})
        if name.endswith(".csv"):
            return _csv_artifact(p, f"{base.as_posix()}/{name}")
        return json.loads(p.read_text(encoding="utf-8"))

    def submit(self, request: ExperimentCreate, actor: str) -> ExperimentStatus:
        from app.core.errors import ServiceNotImplementedError

        raise ServiceNotImplementedError(self.info.name, "experiments run from the CLI "
                                         "(experiments/phase2b/README.md); the API serves stored results", "submit")

    def get(self, experiment_id: str) -> ExperimentStatus:
        from app.core.errors import ServiceNotImplementedError

        raise ServiceNotImplementedError(self.info.name, "experiments run from the CLI", "get")


def _csv_artifact(path: Path, source: str) -> dict[str, Any]:
    """A stored CSV result as JSON rows (numbers typed, NaN as null), capped at CSV_MAX_ROWS."""
    frame = pd.read_csv(path)
    truncated = len(frame) > CSV_MAX_ROWS
    frame = frame.head(CSV_MAX_ROWS)
    rows = json.loads(frame.to_json(orient="records", double_precision=6))
    return {"source": source, "columns": list(frame.columns), "n_rows": len(rows), "truncated": truncated,
            "rows": rows, "result_type": "stored_result"}


def build_analytics_services(ctx: DatasetContext, graph: RoutingGraph, runtime: Any) -> list[Any]:
    return [DemandAnalysisServiceImpl(ctx), AnalyticsServiceImpl(ctx, graph, runtime), EvaluationServiceImpl(ctx)]
