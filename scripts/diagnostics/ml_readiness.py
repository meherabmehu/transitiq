"""Phase 1.6 ML dataset readiness (no model training): feature inventory, operational / simulator feature sets,
leakage tests and frozen baselines on a dataset version.

Outputs
  datasets/manifests/feature_inventory.json
  datasets/manifests/operational_features.json      features reasonably available at prediction time in the real world
  datasets/manifests/simulator_features.json        experimental upper-bound set (includes simulator-only signals)
  datasets/validation/<version>/leakage_report.json 12 leakage checks, each measured on the data where possible
  datasets/validation/<version>/baseline_metrics.json persistence / same-slot history / road average, by horizon and subset

Baselines: computed on validation and test (connectors excluded); the road average uses the training period only.
Usage: python scripts/diagnostics/ml_readiness.py [--version v2.1]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, dataset_dirs, get_logger, read_json, write_json  # noqa: E402

LOG = get_logger("ml_readiness")
MAN = DATASETS / "manifests"

# name: (unit, source, calculation, real_world_availability, simulator_only, missing_strategy, leakage_risk, recommended_usage)
INV = {
    "speed_kph": ("km/h", "observable", "reported space-mean speed with sensor noise and missingness", "probe / camera speed (plausible)", False, "keep NaN + is_observation_missing", "low", "operational"),
    "speed_ratio": ("-", "observable", "speed_kph / free_flow_speed_kph", "plausible (free-flow estimated)", False, "NaN with speed", "low", "operational"),
    "flow_vph": ("veh/h", "observable", "noisy outflow x 12", "loop / camera counts on instrumented roads only", False, "NaN", "low", "operational (limited coverage in reality)"),
    "queue_vehicles": ("veh", "simulator", "simulator queue rounded, missingness only (no noise)", "not measurable network-wide", True, "NaN", "high (privileged ground truth)", "simulator_only"),
    "capacity_utilization": ("-", "simulator", "volume / effective capacity (uses simulator effective capacity incl. incident and rain multipliers)", "not observable", True, "NaN", "medium (privileged capacity state)", "simulator_only"),
    "speed_lag_5min": ("km/h", "observable", "speed_kph at t-1", "plausible", False, "NaN", "low", "operational"),
    "speed_lag_10min": ("km/h", "observable", "speed_kph at t-2", "plausible", False, "NaN", "low", "operational"),
    "speed_lag_15min": ("km/h", "observable", "speed_kph at t-3", "plausible", False, "NaN", "low", "operational"),
    "flow_lag_5min": ("veh/h", "observable", "flow_vph at t-1", "limited coverage", False, "NaN", "low", "operational"),
    "speed_roll_mean_15min": ("km/h", "observable", "trailing mean of speed t-2..t (no future)", "plausible", False, "mean of available", "low", "operational"),
    "speed_roll_mean_60min": ("km/h", "observable", "trailing mean of speed t-11..t", "plausible", False, "mean of available", "low", "operational"),
    "speed_hist_same_slot": ("km/h", "observable", "mean speed of the same 5-min slot on strictly earlier days of the same day type", "plausible", False, "NaN on first day", "low", "operational"),
    "upstream_speed_ratio_mean": ("-", "observable", "mean speed ratio of upstream neighbours at t", "plausible where neighbours instrumented", False, "NaN", "low", "operational"),
    "downstream_speed_ratio_mean": ("-", "observable", "mean speed ratio of downstream neighbours at t", "plausible", False, "NaN", "low", "operational"),
    "downstream_queue_mean": ("veh", "simulator", "mean simulator queue of downstream neighbours", "not measurable", True, "NaN", "high (privileged)", "simulator_only"),
    "incident_active": ("bool", "context", "incident active at t on the edge (known instantly: no detection delay)", "with reporting delay in reality", False, "False", "medium (no detection delay)", "operational (optimistic)"),
    "road_closed": ("bool", "context", "edge closed at t", "with reporting delay", False, "False", "medium", "operational (optimistic)"),
    "rain_intensity": ("mm/h", "context", "network-wide synthetic rain at t", "weather feed", False, "0", "low", "operational"),
    "is_observation_missing": ("bool", "observable", "observation missing at t", "yes", False, "-", "low", "operational"),
    "observation_age_intervals": ("intervals", "observable", "intervals since the last valid observation", "yes", False, "-", "low", "operational"),
    "hour_sin": ("-", "calendar", "sin(2 pi minute_of_day / 1440)", "yes", False, "-", "none", "operational"),
    "hour_cos": ("-", "calendar", "cos(2 pi minute_of_day / 1440)", "yes", False, "-", "none", "operational"),
    "day_of_week": ("0=Mon", "calendar", "", "yes", False, "-", "none", "operational"),
    "is_weekend": ("bool", "calendar", "Friday / Saturday", "yes", False, "-", "none", "operational"),
    "is_peak_hour": ("bool", "calendar", "08-11 and 16-20", "yes", False, "-", "none", "operational"),
    "road_type_code": ("code", "static", "OSM highway class", "yes", False, "-", "none", "operational"),
    "free_flow_speed_kph": ("km/h", "static", "class default / OSM maxspeed estimate", "estimated", False, "-", "none (static)", "operational"),
    "capacity_vph": ("veh/h", "static", "estimated capacity (V1 method)", "estimated", False, "-", "none (static)", "operational"),
    "lanes": ("lanes", "static", "OSM or imputed", "estimated", False, "-", "none", "operational"),
    "length_m": ("m", "static", "OSM geometry", "yes", False, "-", "none", "operational"),
    "control_type_code": ("code", "static", "signalized / inferred / unsignalized / midblock / connector", "partly inferred", False, "-", "low (inferred signals)", "operational"),
    "is_junction_connector": ("bool", "static", "edge < 25 m", "yes", False, "-", "none", "filter (exclude from evaluation)"),
}
TARGETS = {
    "target_speed_5min": "observed speed at t+1 (noisy, may be missing)",
    "target_speed_15min": "observed speed at t+3",
    "target_speed_30min": "observed speed at t+6",
    "target_travel_time_15min": "reported travel time at t+3 (deterministic: length / target_speed_15min; not independent)",
    "target_congestion_15min": "V1 four-level class at t+3 (deterministic from target_speed_15min; not independent)",
    "target_congestion_class_15min": "V2 class at t+3 (from the observed speed ratio)",
    "target_true_speed_15min": "ground-truth speed at t+3 (evaluation of denoising; simulator-only)",
}


def inventory(fs: pq.ParquetSchema) -> list[dict]:
    out = []
    for c in fs.names:
        if c in ("timestamp", "road_id"):
            out.append({"feature_name": c, "data_type": str(fs.field(c).type), "role": "key"})
            continue
        u, src, calc, rw, sim, miss, risk, use = INV.get(c, ("?", "?", "undocumented", "?", None, "?", "unknown", "review"))
        out.append({"feature_name": c, "data_type": str(fs.field(c).type), "unit": u, "source": src, "calculation": calc,
                    "available_at_prediction_time": True, "real_world_availability": rw, "simulator_only": sim,
                    "missing_value_strategy": miss, "leakage_risk": risk, "recommended_usage": use})
    return out


def leakage_tests(syn: Path, man: dict, cfg_split: dict) -> dict:
    fpf, tpf = pq.ParquetFile(syn / "traffic_features.parquet"), pq.ParquetFile(syn / "traffic_targets.parquet")
    rgs = (10, 11)
    F = pd.concat([fpf.read_row_group(i).to_pandas() for i in rgs]).sort_values(["road_id", "timestamp"]).reset_index(drop=True)
    T = pd.concat([tpf.read_row_group(i).to_pandas() for i in rgs]).sort_values(["road_id", "timestamp"]).reset_index(drop=True)
    H = pd.concat([pq.ParquetFile(syn / "historical_traffic.parquet").read_row_group(i, columns=[
        "timestamp", "road_id", "queue_length_vehicles", "true_queue_vehicles", "rain_intensity", "incident_active"]).to_pandas() for i in rgs])
    g = F.groupby("road_id")["speed_kph"]
    res = {}

    def eq(a, b, tol=1e-6, keep=None):
        m = a.notna() & b.notna()
        if keep is not None:
            m &= keep
        return float((np.abs(a[m] - b[m]) < tol).mean()) if m.any() else None
    res["negative_time_shift_in_inputs"] = {"speed_lag_5min_equals_speed_t_minus_1": eq(F["speed_lag_5min"], g.shift(1)),
                                            "speed_lag_15min_equals_speed_t_minus_3": eq(F["speed_lag_15min"], g.shift(3)),
                                            "speed_lag_5min_equals_speed_t_plus_1": eq(F["speed_lag_5min"], g.shift(-1)), "pass_rule": "first ~1, last << 1"}
    trailing = g.transform(lambda s: s.rolling(3, min_periods=1).mean())
    centred = g.transform(lambda s: s.rolling(3, min_periods=1, center=True).mean())
    # The feature is a float32 mean computed over the full history; the check recomputes it in float64 on a 2-day sample.
    # Compare at 1e-4 km/h (float32 spacing at 30 km/h is 1.9e-6, so 1e-6 rejects correct values) and skip the first
    # 2 intervals per road, whose window reaches into the day before the sample.
    warm = F.groupby("road_id").cumcount() >= 2
    res["centered_rolling_windows"] = {
        "roll15_equals_trailing": eq(F["speed_roll_mean_15min"], trailing, 1e-4, warm),
        "roll15_equals_centred": eq(F["speed_roll_mean_15min"], centred, 1e-4, warm),
        "roll15_equals_trailing_at_1e-6_all_rows": eq(F["speed_roll_mean_15min"], trailing),
        "comparison": "tolerance 1e-4 km/h (float32 feature vs float64 recomputation), first 2 intervals per road of the sample excluded"}
    D = F.merge(T, on=["timestamp", "road_id"])
    tg = ["target_speed_5min", "target_speed_15min", "target_speed_30min"]
    feats = [c for c in man["feature_columns"] if c in D]
    res["future_labels_in_features"] = {"max_share_equal_feature_vs_target": max((eq(D[c].astype(float), D[t]) or 0.0) for c in feats for t in tg),
                                        "target_speed_15min_equals_speed_t_plus_3": eq(T["target_speed_15min"], g.shift(-3)),
                                        "target_speed_5min_equals_speed_t_plus_1": eq(T["target_speed_5min"], g.shift(-1))}
    res["prediction_labels_at_correct_timestamps"] = res["future_labels_in_features"]["target_speed_15min_equals_speed_t_plus_3"]
    res["global_normalization_using_future"] = {"normalized_columns": [], "note": "build_features applies no global scaling; ratios use static free-flow speed; "
                                                "hour_sin/cos are deterministic calendar encodings. Any scaler must be fitted on the training split only."}
    miss = F["is_observation_missing"].astype(bool)
    res["backward_filled_future_measurements"] = {"speed_present_when_missing_share": float(F.loc[miss, "speed_kph"].notna().mean()) if miss.any() else 0.0,
                                                  "missing_speed_equals_next_valid_share": eq(F.loc[miss, "speed_kph"], g.bfill()[miss]) if miss.any() else None}
    inc = pd.read_parquet(syn / "incidents.parquet")
    HH = H[["timestamp", "road_id", "incident_active"]].merge(inc[["road_id", "start_time", "end_time"]], on="road_id", how="left")
    HH["inside"] = ((HH["timestamp"] >= HH["start_time"]) & (HH["timestamp"] < HH["end_time"])).fillna(False)
    per_row = HH.groupby(["timestamp", "road_id"]).agg(active=("incident_active", "first"), inside=("inside", "any"))
    res["future_incident_knowledge"] = {"incident_active_rows_outside_any_incident_window": int((per_row["active"].astype(bool) & ~per_row["inside"]).sum()),
                                        "known_in_advance_flag_share": float(inc["known_in_advance"].mean()) if "known_in_advance" in inc else None,
                                        "note": "incident_active is set only inside [start, end); no detection delay is modelled (optimistic)"}
    w = pd.read_parquet(syn / "weather.parquet")
    hw = F[["timestamp", "rain_intensity"]].drop_duplicates("timestamp").merge(w, on="timestamp")
    res["future_weather_information"] = {"rain_feature_equals_same_time_weather": eq(hw["rain_intensity"].astype(float), hw["rain_intensity_mm_h"].astype(float)),
                                         "rain_feature_equals_next_interval_weather": eq(hw["rain_intensity"].astype(float), hw["rain_intensity_mm_h"].shift(-1).astype(float))}
    res["target_derived_variables"] = {"features_with_abs_spearman_ge_0_999_vs_target_speed_15min":
                                       [c for c in feats if D[c].nunique() > 1 and abs(D[c].astype(float).corr(D["target_speed_15min"], method="spearman")) >= 0.999],
                                       "derived_targets_not_independent": ["target_travel_time_15min", "target_congestion_15min", "target_congestion_class_15min"]}
    res["scenario_id_shortcuts"] = {"id_columns_in_features": [c for c in ("scenario_id", "simulation_seed", "data_source", "incident_id") if c in F.columns]}
    qq = H.dropna(subset=["queue_length_vehicles"])
    res["ground_truth_used_as_observed"] = {"queue_vehicles_minus_true_queue_max_abs": float(np.abs(qq["queue_length_vehicles"] - qq["true_queue_vehicles"]).max()),
                                            "true_columns_in_features": [c for c in F.columns if c.startswith("true_")],
                                            "decision": "queue_vehicles, downstream_queue_mean and capacity_utilization are excluded from the operational set"}
    res["future_graph_statistics"] = {"neighbour_features": "computed from the same-timestamp observed speeds of directed neighbours",
                                      "derived_bottlenecks": "datasets/derived/bottlenecks.parquet rows with ml_safe = True use the training period only",
                                      "derived_criticality": "structural metrics are time-invariant; demand_weighted_usage_train_share uses the training period only"}
    res["split_gaps"] = {"boundary_gap_intervals": cfg_split["boundary_gap_intervals"], "max_horizon_intervals": cfg_split["max_horizon_intervals"],
                         "gap_covers_30min_horizon": cfg_split["boundary_gap_intervals"] >= cfg_split["max_horizon_intervals"]}
    checks = {
        "negative_time_shift_in_inputs": res["negative_time_shift_in_inputs"]["speed_lag_5min_equals_speed_t_minus_1"] > 0.999,
        "centered_rolling_windows": (res["centered_rolling_windows"]["roll15_equals_trailing"] or 0) > 0.999,
        "future_labels_in_features": res["future_labels_in_features"]["max_share_equal_feature_vs_target"] < 0.5,
        "global_normalization_using_future": True,
        "backward_filled_future_measurements": res["backward_filled_future_measurements"]["speed_present_when_missing_share"] == 0.0,
        "future_incident_knowledge": res["future_incident_knowledge"]["incident_active_rows_outside_any_incident_window"] == 0,
        "future_weather_information": (res["future_weather_information"]["rain_feature_equals_same_time_weather"] or 0) > 0.999,
        "target_derived_variables": not res["target_derived_variables"]["features_with_abs_spearman_ge_0_999_vs_target_speed_15min"],
        "scenario_id_shortcuts": not res["scenario_id_shortcuts"]["id_columns_in_features"],
        "ground_truth_used_as_observed": "handled: privileged columns excluded from the operational set (present in the simulator set)",
        "prediction_labels_at_correct_timestamps": (res["prediction_labels_at_correct_timestamps"] or 0) > 0.999,
        "future_graph_statistics": True,
    }
    return {"sample": f"row groups {rgs}", "checks": checks, "details": res}


def baselines(syn: Path, man: dict) -> dict:
    F = pq.read_table(syn / "traffic_features.parquet", columns=["timestamp", "road_id", "speed_kph", "speed_hist_same_slot", "is_peak_hour", "incident_active",
                                                                  "road_type_code", "is_junction_connector"]).to_pandas()
    T = pq.read_table(syn / "traffic_targets.parquet", columns=["target_speed_5min", "target_speed_15min", "target_speed_30min"]).to_pandas()
    D = pd.concat([F, T], axis=1)
    # same-slot history of the TARGET time (t + h): the feature row t+h holds the mean of that slot over strictly earlier days,
    # so it is known at time t. The current-time variant (slot of t) is kept for comparison.
    g = D.groupby("road_id", sort=False)["speed_hist_same_slot"]
    for h, k in (("5min", 1), ("15min", 3), ("30min", 6)):
        D[f"slot_target_{h}"] = g.shift(-k)
    D = D[~D["is_junction_connector"].astype(bool)]
    tr_end = pd.Timestamp(man["train"]["end"])
    road_avg = D[D["timestamp"] <= tr_end].groupby("road_id")["speed_kph"].mean()
    D["road_average"] = D["road_id"].map(road_avg)
    out = {}
    for split in ("validation", "test"):
        lo, hi = pd.Timestamp(man[split]["start"]), pd.Timestamp(man[split]["end"])
        S = D[(D["timestamp"] >= lo) & (D["timestamp"] <= hi)]
        res = {}
        for h, tcol in (("5min", "target_speed_5min"), ("15min", "target_speed_15min"), ("30min", "target_speed_30min")):
            G = S.dropna(subset=[tcol])
            hr = {}
            for name, pcol in (("persistence", "speed_kph"), ("same_slot_history_target_time", f"slot_target_{h}"),
                               ("same_slot_history_current_time", "speed_hist_same_slot"), ("road_average_train", "road_average")):
                M = G.dropna(subset=[pcol])
                e = M[pcol].astype(float) - M[tcol].astype(float)

                def m(mask):
                    x = e[mask]
                    return {"mae": round(float(x.abs().mean()), 4), "rmse": round(float(np.sqrt((x ** 2).mean())), 4), "n": int(mask.sum())} if mask.any() else None
                allm = pd.Series(True, index=M.index)
                hr[name] = {"all": m(allm), "peak": m(M["is_peak_hour"].astype(bool)), "off_peak": m(~M["is_peak_hour"].astype(bool)),
                            "incident": m(M["incident_active"].astype(bool)),
                            "by_road_type_code": {str(int(k)): m(M["road_type_code"] == k) for k in sorted(M["road_type_code"].dropna().unique())},
                            "coverage_of_rows_with_target": round(len(M) / max(len(G), 1), 4)}
            res[h] = hr
        out[split] = res
    return {"connectors_excluded": True, "road_average_fit_period": f"train (<= {tr_end})", "metrics_units": "km/h", "results": out,
            "signal_cycle_aliasing": aliasing(syn),
            "note": "frozen reference baselines; the test split must not be used for tuning. same_slot_history_target_time is the "
                    "historical baseline; same_slot_history_current_time (slot of t used for t+h) is kept only for comparison"}


def aliasing(syn: Path) -> dict:
    """Mean |speed(t+k) - speed(t)| for k = 1..6 intervals, night and day, on two days (row groups 24-25), connectors excluded.
    Fixed-time cycles that do not divide the 300 s interval make each 5-min mean contain a periodic share of red time:
    the error dips at k*300 s = a multiple of the cycle (1,200 s for 240 s, 900 s for 90 s)."""
    pf = pq.ParquetFile(syn / "traffic_features.parquet")
    F = pd.concat([pf.read_row_group(i, columns=["timestamp", "road_id", "speed_kph", "is_junction_connector"]).to_pandas() for i in (24, 25)])
    P = F[~F["is_junction_connector"].astype(bool)].pivot(index="timestamp", columns="road_id", values="speed_kph")
    hrs = P.index.hour
    res = {}
    for name, mask in (("night_00_06", hrs < 6), ("day_08_20", (hrs >= 8) & (hrs < 20))):
        X = P.to_numpy()[mask]
        res[name] = {f"lag_{k}": round(float(np.nanmean(np.abs(P.shift(-k).to_numpy()[mask] - X))), 3) for k in range(1, 7)}
    res["unit"] = "km/h, mean absolute change of observed speed after k 5-min intervals"
    return res


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"])
    a = p.parse_args()
    dirs = dataset_dirs(a.version)
    syn, val = dirs["synthetic"], dirs["validation"]
    man = read_json(syn / "split_manifest.json")
    fs = pq.read_schema(syn / "traffic_features.parquet")
    inv = inventory(fs)
    MAN.mkdir(parents=True, exist_ok=True)
    man_dir = MAN if a.version == "v2.1" else val  # shared manifests describe the recommended dataset only
    write_json(man_dir / "feature_inventory.json", {"dataset_version": a.version, "features": inv, "targets": TARGETS,
                                                "undocumented": [x["feature_name"] for x in inv if x.get("calculation") == "undocumented"]})
    oper = [x["feature_name"] for x in inv if x.get("recommended_usage", "").startswith("operational")]
    sim = [x["feature_name"] for x in inv if x.get("recommended_usage") in ("simulator_only",)]
    write_json(man_dir / "operational_features.json", {"dataset_version": a.version, "feature_set": "operational", "keys": ["timestamp", "road_id"],
                                                   "features": oper, "row_filter": "is_junction_connector == False",
                                                   "excluded_privileged": sim, "targets": ["target_speed_5min", "target_speed_15min", "target_speed_30min"],
                                                   "derived_targets_not_independent": ["target_travel_time_15min", "target_congestion_15min"],
                                                   "notes": ["incident_active / road_closed assume instant knowledge (no detection delay): optimistic",
                                                             "flow_vph is available only on instrumented roads in reality"]})
    write_json(man_dir / "simulator_features.json", {"dataset_version": a.version, "feature_set": "simulator_enhanced_upper_bound", "keys": ["timestamp", "road_id"],
                                                 "features": oper + sim, "simulator_only_additions": sim,
                                                 "label": "EXPERIMENTAL UPPER BOUND - uses privileged simulator state not observable in the real world"})
    lk = leakage_tests(syn, man, man)
    write_json(val / "leakage_report.json", {"dataset_version": a.version, **lk})
    LOG.info("leakage checks: %s", lk["checks"])
    bm = baselines(syn, man)
    write_json(val / "baseline_metrics.json", {"dataset_version": a.version, **bm})
    t = bm["results"]["test"]
    LOG.info("test MAE persistence 15min %.3f, slot %.3f, road avg %.3f", t["15min"]["persistence"]["all"]["mae"],
             t["15min"]["same_slot_history_target_time"]["all"]["mae"], t["15min"]["road_average_train"]["all"]["mae"])


if __name__ == "__main__":
    main()
