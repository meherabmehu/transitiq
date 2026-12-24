"""Independent structural, numerical and statistical audit of a dataset version.

Reads the generated files directly (not the earlier validation reports) and writes
datasets/validation/<version>/{schema_report,integrity_report,statistical_summary}.json

Usage: python scripts/diagnostics/audit_dataset.py --version v1|v2
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import PROCESSED, dataset_dirs, get_logger, load_config, write_json  # noqa: E402

LOG = get_logger("audit")
NUM = ["length_m", "free_flow_speed_kph", "capacity_vph", "effective_capacity_vph", "flow_vph", "avg_speed_kph",
       "travel_time_sec", "free_flow_time_sec", "queue_length_vehicles", "true_queue_vehicles", "volume_capacity_ratio",
       "inflow_5min", "outflow_5min", "rain_intensity"]
QS = [0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99]


def describe(x: np.ndarray) -> dict:
    x = x[np.isfinite(x)]
    if not len(x):
        return {"count": 0}
    q = np.quantile(x, QS)
    return {"count": int(len(x)), "mean": float(x.mean()), "std": float(x.std()), "min": float(x.min()), "max": float(x.max()),
            **{f"p{int(p * 100):02d}": float(v) for p, v in zip(QS, q)}, "iqr": float(q[4] - q[2])}


def grouped(df: pd.DataFrame, by: str, col: str = "avg_speed_kph") -> dict:
    g = df.groupby(by, observed=True)[col]
    return {str(k): {"n": int(v.count()), "mean": float(v.mean()), "median": float(v.median()),
                     "p25": float(v.quantile(0.25)), "p75": float(v.quantile(0.75))} for k, v in g}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", choices=["v1", "v2"], default="v1")
    a = p.parse_args()
    cfg = load_config(version=a.version)
    dirs = dataset_dirs(a.version)
    syn, out = dirs["synthetic"], dirs["validation"] if a.version != "v1" else dirs["validation"] / "v1"
    out.mkdir(parents=True, exist_ok=True)
    path = syn / "historical_traffic.parquet"
    pf = pq.ParquetFile(path)
    schema = {f.name: str(f.type) for f in pf.schema_arrow}

    # ---------------- schema report (all parquet files of the version) ----------------
    files = {}
    for f in sorted(syn.glob("*.parquet")):
        m = pq.ParquetFile(f).metadata
        files[f.name] = {"rows": m.num_rows, "columns": m.num_columns, "row_groups": m.num_row_groups,
                         "size_bytes": f.stat().st_size, "compression": m.row_group(0).column(0).compression if m.num_row_groups else None,
                         "schema": {fl.name: str(fl.type) for fl in pq.ParquetFile(f).schema_arrow}}
    write_json(out / "schema_report.json", {"dataset_version": a.version, "files": files})

    cols = [c for c in ["timestamp", "road_id", "road_type", "lanes", "hour", "is_weekend", "is_peak_hour", "incident_active",
                        "road_closed", "congestion_level", "data_quality_flag", "day_of_week", "vehicle_count_5min"] + NUM
            if c in schema]
    df = pq.read_table(path, columns=cols).to_pandas()
    n_edges_sim = int(pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["in_sim_subnetwork"])["in_sim_subnetwork"].sum())
    T = df["timestamp"].nunique()
    expected = n_edges_sim * cfg["simulation"]["days"] * (1440 // cfg["simulation"]["interval_minutes"])
    ts_unique = pd.DatetimeIndex(df["timestamp"].unique()).sort_values()
    steps = np.diff(ts_unique.to_numpy()).astype("timedelta64[s]").astype(float) / 60.0
    valid_ids = set(pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "in_sim_subnetwork"]).query("in_sim_subnetwork")["road_id"])
    floats = {c: df[c].to_numpy(np.float64, na_value=np.nan) for c in NUM if c in df}
    tt_below_ff = (floats["travel_time_sec"] < floats["free_flow_time_sec"] * 0.999)
    integrity = {
        "dataset_version": a.version, "file": str(path.relative_to(path.parents[2])) if a.version == "v1" else str(path.relative_to(path.parents[3])),
        "readable": True, "rows": int(len(df)), "expected_rows_517x30x288": expected, "rows_match_expected": int(len(df)) == expected,
        "columns": len(schema), "unique_timestamps": int(T), "unique_roads": int(df["road_id"].nunique()),
        "timezone": str(ts_unique.tz), "interval_minutes_unique": sorted(set(np.round(steps, 6).tolist())),
        "duplicate_timestamp_road_pairs": int(df.duplicated(["timestamp", "road_id"]).sum()),
        "road_ids_not_in_sim_network": int((~df["road_id"].isin(valid_ids)).sum()),
        "null_counts": {c: int(v) for c, v in df.isna().sum().items() if v},
        "infinite_values": {c: int(np.isinf(v).sum()) for c, v in floats.items() if np.isinf(v).sum()},
        "negative_values": {c: int((v < 0).sum()) for c, v in floats.items() if (v < 0).sum()},
        "zero_travel_time_rows": int((floats["travel_time_sec"] == 0).sum()),
        "travel_time_below_free_flow_rows": int(tt_below_ff.sum()),
        "travel_time_below_free_flow_explanation": "observed speed = true speed x (1 + N(0, speed_noise_cv)) clipped to 1.1 x free-flow speed; sensor noise can therefore report travel times up to ~9 % below free-flow time",
        "travel_time_at_cap_rows": int((floats["travel_time_sec"] >= cfg["simulation"]["max_edge_travel_time_s"] - 1e-3).sum()),
        "speed_above_1_1_ffs_rows": int((floats["avg_speed_kph"] > 1.1 * floats["free_flow_speed_kph"] + 1e-3).sum()),
        "congestion_level_values": sorted(int(x) for x in df["congestion_level"].dropna().unique()),
        "data_quality_flag_values": df["data_quality_flag"].value_counts().to_dict(),
        "travel_time_vs_length_over_speed_max_rel_diff": float(np.nanmax(np.abs(floats["travel_time_sec"] / (floats["length_m"] / floats["avg_speed_kph"] * 3.6) - 1))),
        "speed_exactly_equal_to_ffs_share": float(np.nanmean(np.isclose(floats["avg_speed_kph"], floats["free_flow_speed_kph"]))),
    }
    # referential integrity of companion tables
    zones = pd.read_parquet(syn / "demand_zones.parquet")
    od = pq.read_table(syn / "od_demand.parquet", columns=["origin_zone", "destination_zone", "realized_trips"]).to_pandas()
    inc = pd.read_parquet(syn / "incidents.parquet")
    integrity["od_zone_refs_valid"] = bool(od["origin_zone"].isin(zones["zone_id"]).all() and od["destination_zone"].isin(zones["zone_id"]).all())
    integrity["incident_road_refs_valid"] = bool(inc["road_id"].isin(valid_ids).all())
    integrity["od_total_trips"] = int(od["realized_trips"].sum())
    integrity["incidents"] = int(len(inc))
    write_json(out / "integrity_report.json", integrity)

    # ---------------- statistical summary ----------------
    d = df.assign(speed_ratio=floats["avg_speed_kph"] / floats["free_flow_speed_kph"],
                  lane_cat=pd.cut(df["lanes"], [0, 1, 2, 3, 99], labels=["1", "2", "3", "4+"]),
                  weather=np.where(floats["rain_intensity"] >= 4, "heavy_rain", np.where(floats["rain_intensity"] > 0, "light_rain", "dry")),
                  day=df["timestamp"].dt.day)
    stats = {"dataset_version": a.version, "label": "SYNTHETIC simulated observations (sensor layer)",
             "overall": {c: describe(v) for c, v in floats.items()},
             "speed_ratio": describe(d["speed_ratio"].to_numpy()),
             "congestion_level_share": d["congestion_level"].value_counts(normalize=True, dropna=True).sort_index().to_dict(),
             "by_hour": grouped(d, "hour"), "by_day": grouped(d, "day"), "by_weekend": grouped(d, "is_weekend"),
             "by_road_type": grouped(d, "road_type"), "by_lane_category": grouped(d, "lane_cat"),
             "by_peak": grouped(d, "is_peak_hour"), "by_weather": grouped(d, "weather"), "by_incident": grouped(d, "incident_active"),
             "by_congestion_level": grouped(d, "congestion_level"),
             "flow_by_hour": grouped(d, "hour", "flow_vph"), "queue_by_hour": grouped(d, "hour", "queue_length_vehicles")}
    # per-segment spread and temporal / spatial structure on the [T, N] speed matrix
    order = df.sort_values(["timestamp", "road_id"]) if not df["timestamp"].is_monotonic_increasing else df
    roads = np.sort(df["road_id"].unique())
    S = order.pivot_table(index="timestamp", columns="road_id", values="avg_speed_kph", observed=True).reindex(columns=roads).to_numpy()
    per_seg = np.nanmedian(S, axis=0)
    stats["per_segment_median_speed"] = describe(per_seg)

    def acf(k: int) -> float:
        a_, b_ = S[:-k], S[k:]
        m = np.isfinite(a_) & np.isfinite(b_)
        ma, mb = np.where(m, a_, np.nan), np.where(m, b_, np.nan)
        num = np.nanmean((ma - np.nanmean(ma, 0)) * (mb - np.nanmean(mb, 0)), 0)
        den = np.nanstd(ma, 0) * np.nanstd(mb, 0)
        with np.errstate(invalid="ignore", divide="ignore"):
            return float(np.nanmedian(num / den))
    stats["temporal_autocorrelation_median_over_roads"] = {f"lag_{k * 5}min": acf(k) for k in (1, 3, 6, 12, 288)}
    # persistence predictability (what a trivial model achieves)
    a1, b1 = S[:-3].ravel(), S[3:].ravel()
    m = np.isfinite(a1) & np.isfinite(b1)
    stats["persistence_15min_mae_kph"] = float(np.mean(np.abs(a1[m] - b1[m])))
    stats["persistence_15min_r2"] = float(1 - np.mean((a1[m] - b1[m]) ** 2) / np.var(b1[m]))
    # spatial: correlation of each road with its downstream neighbours
    e = pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "source_node", "target_node"]).set_index("road_id").loc[roads]
    by_src: dict[int, list[int]] = {}
    for j, s_ in enumerate(e["source_node"]):
        by_src.setdefault(int(s_), []).append(j)
    cors = []
    for i, (s_, t_) in enumerate(zip(e["source_node"], e["target_node"])):
        for j in by_src.get(int(t_), []):
            if e["target_node"].iloc[j] == s_:
                continue
            x, y = S[:, i], S[:, j]
            mm = np.isfinite(x) & np.isfinite(y)
            if mm.sum() > 100 and np.std(x[mm]) > 1e-6 and np.std(y[mm]) > 1e-6:
                cors.append(np.corrcoef(x[mm], y[mm])[0, 1])
    stats["spatial_correlation_downstream_pairs"] = describe(np.array(cors))
    # relationships
    hourly = d.groupby(d["timestamp"].dt.floor("h")).agg(speed=("avg_speed_kph", "mean"), flow=("flow_vph", "mean"),
                                                          queue=("queue_length_vehicles", "mean"))
    stats["correlations"] = {
        "hourly_mean_flow_vs_mean_speed": float(hourly["flow"].corr(hourly["speed"])),
        "hourly_mean_flow_vs_mean_queue": float(hourly["flow"].corr(hourly["queue"])),
        "vc_ratio_vs_travel_time_index_spearman": float(pd.Series(floats["volume_capacity_ratio"]).corr(
            pd.Series(floats["travel_time_sec"] / floats["free_flow_time_sec"]), method="spearman")),
    }
    stats["daily_mean_speed_sd_kph"] = float(d.groupby("day")["avg_speed_kph"].mean().std())
    od_daily = pq.read_table(syn / "od_demand.parquet", columns=["timestamp", "realized_trips"]).to_pandas()
    stats["demand_trips_per_day"] = describe(od_daily.groupby(od_daily["timestamp"].dt.date)["realized_trips"].sum().to_numpy(float))
    stats["incident_duration_min"] = describe(inc["duration_min"].to_numpy(float))
    stats["deterministic_redundancies"] = [
        "travel_time_sec = length_m / avg_speed_kph x 3.6 exactly (same information as speed)",
        "congestion_level is a fixed threshold function of avg_speed_kph / free_flow_speed_kph",
        "flow_vph = vehicle_count_5min x 12",
    ]
    write_json(out / "statistical_summary.json", stats)
    LOG.info("Audit written to %s", out)


if __name__ == "__main__":
    main()
