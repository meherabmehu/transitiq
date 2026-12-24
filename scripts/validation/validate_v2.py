"""Validation of the V2 dataset (datasets/synthetic/v2).

Writes datasets/validation/v2/:
  traffic_validation.json   structural, physical and conservation checks of historical_traffic
  feature_validation.json   causality / alignment / leakage checks of traffic_features
  target_validation.json    target alignment, null handling, class balance, derived-target redundancy
  split_validation.json     chronological split integrity and per-split distributions
  quality_report.md         human-readable summary of all checks

Simple reference predictors (persistence, same-slot history) are evaluated on the
validation split only to characterise how predictable the targets are; no model is trained.

Usage: python scripts/validation/validate_v2.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import PROCESSED, assert_canonical_pairing, dataset_dirs, get_logger, load_config, read_json  # noqa: E402
from scripts.common import write_json as _write_json  # noqa: E402

LOG = get_logger("validate_v2")
VERSION = "v2"  # set by --version (v2 | v2.1)
DIRS = dataset_dirs(VERSION)
SYN, OUT = DIRS["synthetic"], DIRS["validation"]
CLASSES = {"free", "light", "moderate", "heavy", "severe", "closed", "unknown"}
# Stored counts are rounded to 3 decimals (generate_traffic.py), so an identity of n stored terms can differ from zero by
# up to n x 0.0005 even when the engine conserves exactly (the engine itself is checked at full precision in
# tests/test_queue_model_v2.py). Per-edge conservation has 5 terms, the carry-over identity 3.
ROUND_HALF = 5e-4
TOL_CONS = 5 * ROUND_HALF + 1e-4  # + float32 storage slack
TOL_CARRY = 3 * ROUND_HALF + 1e-4


def write_json(path: Path, payload: object) -> None:
    """Guarded write: the output must belong to the dataset being validated (module SYN)."""
    assert_canonical_pairing(SYN, path)
    _write_json(path, payload)


class Checks:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, group: str, name: str, passed: bool, detail: object = None) -> None:
        self.items.append({"group": group, "check": name, "passed": bool(passed), "detail": detail})
        (LOG.info if passed else LOG.error)("[%s] %s: %s %s", group, "PASS" if passed else "FAIL", name, "" if detail is None else detail)

    def of(self, group: str) -> list[dict]:
        return [i for i in self.items if i["group"] == group]


def f64(s: pd.Series) -> np.ndarray:
    return pd.to_numeric(s, errors="coerce").to_numpy(np.float64, na_value=np.nan)


def validate_traffic(cfg: dict, chk: Checks) -> dict:
    pf = pq.ParquetFile(SYN / "historical_traffic.parquet")
    sim_ids = set(pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "in_sim_subnetwork"]).query("in_sim_subnetwork")["road_id"])
    step = pd.Timedelta(minutes=cfg["simulation"]["interval_minutes"])
    a = {k: 0 for k in ["dup", "bad_ref", "bad_step", "inf", "neg", "speed", "tt", "cls", "true_cls", "closed_label", "unknown_label",
                        "age", "tt_below_ff", "decomp", "closed_inflow", "stand_rows"]}
    a["cons"] = a["carry"] = 0.0
    prev_ts = prev_end = prev_age = None
    roads_per_ts: set[int] = set()
    cls_counts: dict[str, int] = {}
    true_cls_counts: dict[str, int] = {}
    agree = n_lab = 0
    for rg in range(pf.num_row_groups):
        df = pf.read_row_group(rg).to_pandas()
        n_e = df["road_id"].nunique()
        a["dup"] += int(df.duplicated(["timestamp", "road_id"]).sum())
        a["bad_ref"] += int((~df["road_id"].isin(sim_ids)).sum())
        ts = df["timestamp"].drop_duplicates().sort_values()
        a["bad_step"] += int((ts.diff().dropna() != step).sum()) + int(prev_ts is not None and ts.iloc[0] - prev_ts != step)
        prev_ts = ts.iloc[-1]
        roads_per_ts.update(df.groupby("timestamp")["road_id"].nunique().unique().tolist())
        num = df.select_dtypes(include=[np.number])
        a["inf"] += int(np.isinf(num.to_numpy(np.float64, na_value=np.nan)).sum())
        for c in ["inflow_5min", "outflow_5min", "true_queue_vehicles", "running_vehicles", "true_travel_time_sec", "running_time_sec",
                  "signal_delay_sec", "queue_delay_sec", "observation_age_intervals"]:
            a["neg"] += int((f64(df[c]) < -1e-6).sum())
        spd, ffs, L = f64(df["avg_speed_kph"]), f64(df["free_flow_speed_kph"]), f64(df["length_m"])
        a["speed"] += int(((spd < 0) | (spd > ffs * 1.1 + 1e-3)).sum())
        tt = f64(df["travel_time_sec"])
        a["tt"] += int((np.abs(L / spd * 3.6 - tt) > 0.01 * tt + 0.01).sum())
        a["cls"] += int((~df["congestion_class"].isin(CLASSES)).sum())
        a["true_cls"] += int((~df["true_congestion_class"].isin(CLASSES - {"unknown"})).sum())
        closed = df["road_closed"].to_numpy(bool)
        a["closed_label"] += int(((df["congestion_class"] == "closed").to_numpy() != closed).sum())
        unk = (df["congestion_class"] == "unknown").to_numpy()
        a["unknown_label"] += int((unk != (np.isnan(spd) & ~closed)).sum())
        age = df["observation_age_intervals"].to_numpy(np.int64).reshape(-1, n_e)
        # sensor missingness: queue_length_vehicles is NaN exactly when the sensor reported nothing. data_quality_flag
        # cannot be used here because "road_closed" takes precedence over a missing flag on closed roads.
        miss = df["queue_length_vehicles"].isna().to_numpy().reshape(-1, n_e)
        exp_age = np.zeros_like(age)
        run = prev_age if prev_age is not None else np.zeros(n_e, np.int64)
        for k in range(len(age)):
            run = np.where(miss[k], run + 1, 0)
            exp_age[k] = run
        prev_age = run
        a["age"] += int((exp_age != age).sum())
        ttt, tff = f64(df["true_travel_time_sec"]), f64(df["free_flow_time_sec"])
        a["tt_below_ff"] += int((ttt < tff * (1 - 1e-3)).sum())
        dec = f64(df["running_time_sec"]) + f64(df["signal_delay_sec"]) + f64(df["queue_delay_sec"])
        a["decomp"] += int((np.abs(dec - ttt) > 0.01 + 1e-3 * ttt).sum())
        a["closed_inflow"] += float(f64(df["inflow_5min"])[closed].sum())
        a["stand_rows"] += int(df["true_standstill"].sum())
        end = f64(df["running_vehicles"]) + f64(df["true_queue_vehicles"])
        a["cons"] = max(a["cons"], float(np.nanmax(np.abs(f64(df["occupancy_start_vehicles"]) + f64(df["inflow_5min"]) - f64(df["outflow_5min"]) - end))))
        start = f64(df["occupancy_start_vehicles"]).reshape(-1, n_e)
        endm = end.reshape(-1, n_e)
        c = float(np.abs(start[1:] - endm[:-1]).max()) if len(start) > 1 else 0.0
        if prev_end is not None:
            c = max(c, float(np.abs(start[0] - prev_end).max()))
        prev_end = endm[-1]
        a["carry"] = max(a["carry"], c)
        for k, v in df["congestion_class"].value_counts().items():
            cls_counts[k] = cls_counts.get(k, 0) + int(v)
        for k, v in df["true_congestion_class"].value_counts().items():
            true_cls_counts[k] = true_cls_counts.get(k, 0) + int(v)
        lab = ~df["congestion_class"].isin(["unknown"]).to_numpy()
        agree += int((df["congestion_class"].to_numpy()[lab] == df["true_congestion_class"].to_numpy()[lab]).sum())
        n_lab += int(lab.sum())
    n_sim = len(sim_ids)
    chk.add("traffic", "no duplicate (timestamp, road_id)", a["dup"] == 0, a["dup"])
    chk.add("traffic", "all road ids are simulation edges", a["bad_ref"] == 0, a["bad_ref"])
    chk.add("traffic", "regular 5-minute timestamps", a["bad_step"] == 0, a["bad_step"])
    chk.add("traffic", "complete road coverage per timestamp", roads_per_ts == {n_sim}, sorted(roads_per_ts))
    chk.add("traffic", "no infinite values", a["inf"] == 0, a["inf"])
    chk.add("traffic", "no negative flows, queues, times or ages", a["neg"] == 0, a["neg"])
    chk.add("traffic", "observed speeds within [0, 1.1 x free-flow]", a["speed"] == 0, a["speed"])
    chk.add("traffic", "observed travel time consistent with speed and length", a["tt"] == 0, a["tt"])
    chk.add("traffic", "congestion_class values valid", a["cls"] == 0, a["cls"])
    chk.add("traffic", "true_congestion_class values valid", a["true_cls"] == 0, a["true_cls"])
    chk.add("traffic", "'closed' label iff road closed", a["closed_label"] == 0, a["closed_label"])
    chk.add("traffic", "'unknown' label iff observation missing", a["unknown_label"] == 0, a["unknown_label"])
    chk.add("traffic", "observation_age_intervals counts intervals since last observation", a["age"] == 0, a["age"])
    chk.add("traffic", "true travel time >= free-flow time", a["tt_below_ff"] == 0, a["tt_below_ff"])
    chk.add("traffic", "running + signal + queue delay = true travel time", a["decomp"] == 0, a["decomp"])
    chk.add("traffic", "closed roads receive no inflow", a["closed_inflow"] <= 1e-6, a["closed_inflow"])
    chk.add("traffic", "per-edge vehicle conservation", a["cons"] <= TOL_CONS, round(a["cons"], 6))
    chk.add("traffic", "occupancy carried over between intervals", a["carry"] <= TOL_CARRY, round(a["carry"], 6))
    ns = pd.read_parquet(SYN / "network_state.parquet")
    bal = ns["cum_generated"] - (ns["cum_completed"] + ns["cum_diverted_closure"] + ns["cum_diverted_gridlock"]
                                 + ns["cum_unserved"] + ns["cum_in_network"] + ns["cum_waiting_at_origin"])
    last = ns.iloc[-1]
    chk.add("traffic", "network-wide vehicle conservation", float(bal.abs().max()) <= 1.0, float(bal.abs().max()))
    chk.add("traffic", "no vehicles deleted by a gridlock rule", float(last["cum_diverted_gridlock"]) == 0.0, float(last["cum_diverted_gridlock"]))
    unfinished = float(last["cum_in_network"] + last["cum_waiting_at_origin"])
    ns_days = ns.assign(d=ns["timestamp"].dt.date).groupby("d").last()
    overnight = ns[ns["timestamp"].dt.hour == 4].groupby(ns["timestamp"].dt.date)[["cum_in_network", "cum_waiting_at_origin"]].mean().sum(axis=1)
    chk.add("traffic", "network recovers overnight (04:00 load < 1 % of daily trips every day)",
            bool((overnight < 0.01 * cfg["demand"]["base_daily_trips"]).all()), {"max_04h_load": float(overnight.max())})
    rep = {"rows": int(pf.metadata.num_rows), "columns": pf.metadata.num_columns, "congestion_class_counts": cls_counts,
           "true_congestion_class_counts": true_cls_counts, "observed_vs_true_class_agreement": agree / max(n_lab, 1),
           "standstill_rows": a["stand_rows"], "unfinished_at_end": unfinished,
           "final_counters": {k: float(v) for k, v in last.items() if k.startswith("cum_")},
           "daily_completed": ns_days["cum_completed"].diff().fillna(ns_days["cum_completed"]).round(0).tolist()}
    write_json(OUT / "traffic_validation.json", {"dataset_version": VERSION, "checks": chk.of("traffic"), **rep})
    return rep


def mat(df: pd.DataFrame, col: str, roads: np.ndarray) -> np.ndarray:
    return df.pivot(index="timestamp", columns="road_id", values=col).sort_index()[roads].to_numpy(float)


def validate_features(chk: Checks) -> dict:
    man = read_json(SYN / "split_manifest.json")
    fpf, tpf, hpf = (pq.ParquetFile(SYN / f) for f in ["traffic_features.parquet", "traffic_targets.parquet", "historical_traffic.parquet"])
    chk.add("features", "feature/target/traffic row counts match", fpf.metadata.num_rows == tpf.metadata.num_rows == hpf.metadata.num_rows,
            [fpf.metadata.num_rows, tpf.metadata.num_rows, hpf.metadata.num_rows])
    rg = min(3, hpf.num_row_groups - 2)
    h = pd.concat([hpf.read_row_group(i, columns=["timestamp", "road_id", "avg_speed_kph", "observation_age_intervals"]).to_pandas() for i in (rg, rg + 1)])
    f = pd.concat([fpf.read_row_group(i).to_pandas() for i in (rg, rg + 1)])
    roads = np.sort(h["road_id"].unique())
    s = mat(h, "avg_speed_kph", roads)
    eq = lambda x, y: bool(np.allclose(x, y, equal_nan=True, atol=1e-3))  # noqa: E731
    chk.add("features", "speed_kph equals observed speed at t", eq(mat(f, "speed_kph", roads), s))
    for col, k in [("speed_lag_5min", 1), ("speed_lag_10min", 2), ("speed_lag_15min", 3)]:
        chk.add("features", f"{col} equals speed at t-{k}", eq(mat(f, col, roads)[k:], s[:-k]))
    roll = pd.DataFrame(s).rolling(3, min_periods=1).mean().to_numpy()
    chk.add("features", "speed_roll_mean_15min uses t-2..t only", eq(mat(f, "speed_roll_mean_15min", roads)[2:], roll[2:]))
    chk.add("features", "observation_age_intervals equals traffic table", eq(mat(f, "observation_age_intervals", roads), mat(h, "observation_age_intervals", roads)))
    # same-slot history: day d equals mean of earlier same-type days (checked on the first two weekdays of the dataset)
    first = pd.concat([hpf.read_row_group(i, columns=["timestamp", "road_id", "avg_speed_kph", "is_weekend"]).to_pandas() for i in range(3)])
    ff = pd.concat([fpf.read_row_group(i, columns=["timestamp", "road_id", "speed_hist_same_slot"]).to_pandas() for i in range(3)])
    days = sorted(first["timestamp"].dt.date.unique())
    wk = [d for d in days if not first.loc[first["timestamp"].dt.date == d, "is_weekend"].iloc[0]]
    ok_hist = True
    if len(wk) >= 2:
        d0, d1 = wk[0], wk[1]
        h0 = first[first["timestamp"].dt.date == d0]
        f0 = ff[ff["timestamp"].dt.date == d0]
        f1 = ff[ff["timestamp"].dt.date == d1]
        ok_hist = bool(f0["speed_hist_same_slot"].isna().all()) and eq(mat(f1, "speed_hist_same_slot", roads), mat(h0, "avg_speed_kph", roads))
    chk.add("features", "speed_hist_same_slot uses strictly earlier days of the same type", ok_hist)
    leak = set(man["feature_columns"]) & set(man["excluded_simulator_internal_columns"] + man["target_columns"])
    chk.add("features", "no simulator-internal, ground-truth or target columns among features", not leak, sorted(leak))
    # feature/target association (flags near-deterministic leakage, not a model)
    t = pd.concat([tpf.read_row_group(i, columns=["timestamp", "road_id", "target_speed_15min"]).to_pandas() for i in (rg, rg + 1)])
    ft = f.merge(t, on=["timestamp", "road_id"])
    cors = {}
    for c in man["feature_columns"]:
        if c in ft and pd.api.types.is_numeric_dtype(ft[c]) and ft[c].nunique() > 1:
            cors[c] = float(ft[c].astype(float).corr(ft["target_speed_15min"], method="spearman"))
    top = max(cors.items(), key=lambda kv: abs(kv[1]) if np.isfinite(kv[1]) else 0)
    chk.add("features", "no feature is a near-copy of the 15-min target (|spearman| < 0.995)", abs(top[1]) < 0.995, {"max": top})
    nulls = {c: float(v) for c, v in f.isna().mean().items() if v > 0}
    rep = {"n_features": len(man["feature_columns"]), "feature_columns": man["feature_columns"], "null_rates_sample_days": nulls,
           "spearman_with_target_speed_15min": dict(sorted(cors.items(), key=lambda kv: -abs(kv[1]) if np.isfinite(kv[1]) else 0))}
    write_json(OUT / "feature_validation.json", {"dataset_version": VERSION, "checks": chk.of("features"), **rep})
    return rep


def split_of(ts: pd.Series, man: dict) -> pd.Series:
    out = pd.Series("excluded_gap", index=ts.index)
    for k in ("train", "validation", "test"):
        lo, hi = pd.Timestamp(man[k]["start"]), pd.Timestamp(man[k]["end"])
        out[(ts >= lo) & (ts <= hi)] = k
    return out


def validate_targets_and_split(cfg: dict, chk: Checks) -> tuple[dict, dict]:
    man = read_json(SYN / "split_manifest.json")
    tpf = pq.ParquetFile(SYN / "traffic_targets.parquet")
    hpf = pq.ParquetFile(SYN / "historical_traffic.parquet")
    rg = min(3, hpf.num_row_groups - 2)
    h = pd.concat([hpf.read_row_group(i, columns=["timestamp", "road_id", "avg_speed_kph", "true_speed_kph", "congestion_class",
                                                  "length_m", "road_closed"]).to_pandas() for i in (rg, rg + 1)])
    t = pd.concat([tpf.read_row_group(i).to_pandas() for i in (rg, rg + 1)])
    roads = np.sort(h["road_id"].unique())
    s = mat(h, "avg_speed_kph", roads)
    eq = lambda x, y: bool(np.allclose(x, y, equal_nan=True, atol=1e-3))  # noqa: E731
    for col, k in [("target_speed_5min", 1), ("target_speed_15min", 3), ("target_speed_30min", 6)]:
        chk.add("targets", f"{col} equals observed speed at t+{k}", eq(mat(t, col, roads)[:-k], s[k:]))
    chk.add("targets", "target_true_speed_15min equals true speed at t+3", eq(mat(t, "target_true_speed_15min", roads)[:-3], mat(h, "true_speed_kph", roads)[3:]))
    codes = {"free": 0, "light": 1, "moderate": 2, "heavy": 3, "severe": 4}
    hc = h.assign(code=h["congestion_class"].map(codes).astype(float))
    chk.add("targets", "target_congestion_class_15min equals class at t+3 (closed/unknown -> null)",
            eq(mat(t, "target_congestion_class_15min", roads)[:-3], mat(hc, "code", roads)[3:]))
    closed_next = mat(h, "road_closed", roads)[3:].astype(bool)
    chk.add("targets", "targets null when the road is closed at t+h", bool(np.isnan(mat(t, "target_speed_15min", roads)[:-3][closed_next]).all()))
    L = mat(h, "length_m", roads)
    tt_d = mat(t, "target_travel_time_15min", roads)
    sp15 = mat(t, "target_speed_15min", roads)
    red = float(np.nanmax(np.abs(tt_d - L / sp15 * 3.6) / (L / sp15 * 3.6)))
    chk.add("targets", "target_travel_time_15min is length / target_speed_15min (documented redundancy)", red < 1e-2, red)
    last = tpf.read_row_group(tpf.num_row_groups - 1, columns=["timestamp", "target_speed_30min"]).to_pandas()
    tail = last[last["timestamp"] > last["timestamp"].max() - pd.Timedelta(minutes=30)]
    chk.add("targets", "no targets beyond dataset end", bool(tail["target_speed_30min"].isna().all()))

    # full-dataset per-split statistics (targets + simple reference predictors on the validation split)
    cols = ["timestamp", "road_id", "target_speed_15min", "target_true_speed_15min", "target_congestion_class_15min", "target_congestion_15min"]
    T = pq.read_table(SYN / "traffic_targets.parquet", columns=cols).to_pandas()
    F = pq.read_table(SYN / "traffic_features.parquet", columns=["speed_kph", "speed_hist_same_slot", "free_flow_speed_kph"]).to_pandas()
    T["split"] = split_of(T["timestamp"], man).to_numpy()
    T = pd.concat([T, F], axis=1)
    per = {}
    for k, g in T.groupby("split"):
        cc = g["target_congestion_class_15min"].value_counts(normalize=True, dropna=True).sort_index()
        per[k] = {"rows": int(len(g)), "timestamps": int(g["timestamp"].nunique()),
                  "target_speed_15min_null_rate": float(g["target_speed_15min"].isna().mean()),
                  "target_speed_15min_mean": float(g["target_speed_15min"].mean()),
                  "target_speed_ratio_15min_median": float((g["target_speed_15min"] / g["free_flow_speed_kph"]).median()),
                  "congestion_class_share": {list(codes)[int(i)]: float(v) for i, v in cc.items()},
                  "v1_congestion_level_share": {str(int(i)): float(v) for i, v in g["target_congestion_15min"].value_counts(normalize=True).sort_index().items()},
                  "observed_minus_true_speed_mae": float((g["target_speed_15min"] - g["target_true_speed_15min"]).abs().mean())}
    v = T[T["split"] == "validation"].dropna(subset=["target_speed_15min"])
    base = {}
    for name, pred in [("persistence_speed_t", v["speed_kph"]), ("same_slot_history", v["speed_hist_same_slot"]), ("free_flow_speed", v["free_flow_speed_kph"])]:
        m = pred.notna()
        err = (pred[m] - v.loc[m, "target_speed_15min"])
        base[name] = {"mae_kph": float(err.abs().mean()), "rmse_kph": float(np.sqrt((err ** 2).mean())), "coverage": float(m.mean())}
    minority = min(per["test"]["congestion_class_share"].values()) if per.get("test") else None
    chk.add("targets", "every congestion class occurs in train, validation and test",
            all(len(per[k]["congestion_class_share"]) == 5 for k in ("train", "validation", "test")),
            {k: per[k]["congestion_class_share"] for k in ("train", "validation", "test")})
    trep = {"dataset_version": VERSION, "checks": chk.of("targets"), "per_split": per, "reference_predictors_validation_split": base,
            "smallest_test_class_share": minority, "derived_targets": man.get("derived_targets", {}),
            "notes": ["No resampling is applied; the test split keeps its original distribution.",
                      "Reference predictors characterise target difficulty; they are not trained models."]}
    write_json(OUT / "target_validation.json", trep)

    # split
    step = pd.Timedelta(minutes=man["interval_minutes"])
    hor = man["max_horizon_intervals"] * step
    tr, va, te = ((pd.Timestamp(man[k]["start"]), pd.Timestamp(man[k]["end"])) for k in ("train", "validation", "test"))
    chk.add("split", "splits chronological and disjoint", tr[1] < va[0] <= va[1] < te[0] <= te[1])
    chk.add("split", "train targets do not reach validation", tr[1] + hor < va[0])
    chk.add("split", "validation targets do not reach test", va[1] + hor < te[0])
    by_ts = T.groupby("timestamp")["split"].nunique()
    chk.add("split", "all roads of a timestamp share one split", bool((by_ts == 1).all()))
    n_e = T["road_id"].nunique()
    chk.add("split", "test split complete (timestamps x roads, no resampling)", per["test"]["rows"] == per["test"]["timestamps"] * n_e,
            [per["test"]["rows"], per["test"]["timestamps"] * n_e])
    days = {k: sorted({str(x) for x in pd.to_datetime(T.loc[T["split"] == k, "timestamp"]).dt.day_name().unique()}) for k in ("train", "validation", "test")}
    srep = {"dataset_version": VERSION, "checks": chk.of("split"), "train": man["train"], "validation": man["validation"], "test": man["test"],
            "boundary_gap_intervals": man["boundary_gap_intervals"], "max_horizon_intervals": man["max_horizon_intervals"],
            "day_names_per_split": days, "rows_per_split": {k: per[k]["rows"] for k in per}}
    write_json(OUT / "split_validation.json", srep)
    return trep, srep


def check_determinism(chk: Checks) -> dict:
    """Same seed reproduces day 1 of the stored V2 table; a different seed differs (as for V1)."""
    import logging

    from scripts.generation.generate_traffic import run
    gc = read_json(SYN / "generation_config.json")
    meta = read_json(SYN / "generation_metadata.json")
    logging.disable(logging.INFO)
    try:
        same = run(gc["seed"], 1, meta["interval_minutes"], Path("."), gc["config"], write_outputs=False)["last_day"]
        other = run(gc["seed"] + 1, 1, meta["interval_minutes"], Path("."), gc["config"], write_outputs=False)["last_day"]
    finally:
        logging.disable(logging.NOTSET)
    stored = pq.ParquetFile(SYN / "historical_traffic.parquet").read_row_group(0).to_pandas()
    cols = ["avg_speed_kph", "flow_vph", "true_queue_vehicles", "inflow_5min", "outflow_5min", "true_travel_time_sec"]
    identical = all(np.allclose(f64(stored[c]), f64(same[c]), equal_nan=True) for c in cols)
    rel = float(np.nanmean(np.abs(f64(same["outflow_5min"]) - f64(other["outflow_5min"])))) / max(float(np.nanmean(f64(same["outflow_5min"]))), 1e-9)
    chk.add("traffic", "same seed reproduces identical data (day 1)", identical)
    chk.add("traffic", "different seed produces different data", rel > 0.01, round(rel, 4))
    return {"same_seed_identical": identical, "different_seed_relative_outflow_difference": rel}


def write_report(chk: Checks, traffic: dict) -> None:
    n_fail = sum(not i["passed"] for i in chk.items)
    lines = [f"# {VERSION.upper()} dataset quality report", "", f"SYNTHETIC data generated by the {VERSION.upper()} queue model; not observed Dhaka traffic.", "",
             f"Checks: {len(chk.items)}, failed: {n_fail}", "", "| group | check | result | detail |", "|---|---|---|---|"]
    for i in chk.items:
        d = str(i["detail"]) if i["detail"] is not None else ""
        lines.append(f"| {i['group']} | {i['check']} | {'PASS' if i['passed'] else 'FAIL'} | {d[:120].replace('|', '/')} |")
    lines += ["", f"Observed vs true congestion-class agreement: {traffic['observed_vs_true_class_agreement']:.3f}"]
    assert_canonical_pairing(SYN, OUT / "quality_report.md")
    (OUT / "quality_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--skip-determinism", action="store_true", help="skip the two 1-day regeneration runs (~2 min)")
    p.add_argument("--version", default="v2", choices=["v2", "v2.1"])
    a = p.parse_args()
    global VERSION, DIRS, SYN, OUT
    VERSION, DIRS = a.version, dataset_dirs(a.version)
    SYN, OUT = DIRS["synthetic"], DIRS["validation"]
    cfg = load_config(version=a.version)
    OUT.mkdir(parents=True, exist_ok=True)
    chk = Checks()
    traffic = validate_traffic(cfg, chk)
    if not a.skip_determinism:
        traffic["determinism"] = check_determinism(chk)
        rep = read_json(OUT / "traffic_validation.json")
        write_json(OUT / "traffic_validation.json", {**rep, "checks": chk.of("traffic"), "determinism": traffic["determinism"]})
    validate_features(chk)
    validate_targets_and_split(cfg, chk)
    write_report(chk, traffic)
    n_fail = sum(not i["passed"] for i in chk.items)
    LOG.info("%d checks, %d failed", len(chk.items), n_fail)
    if n_fail:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
