"""Feature-leakage and target-redundancy audit of a dataset version (no model training).

Writes datasets/validation/<version>/leakage_audit.json:
* feature / target inventory (the actual column counts),
* determinism of the derived targets (travel time, congestion class) from target_speed_15min,
* Spearman association of every feature with target_speed_15min (near-copies flag leakage),
* whether 'observed' queue features equal the simulator's true queue (privileged information),
* per-split class shares and reference-predictor errors (persistence, same-slot history, free-flow speed).

Usage: python scripts/diagnostics/leakage_audit.py --version v1|v2
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import dataset_dirs, get_logger, load_config, read_json, write_json  # noqa: E402

LOG = get_logger("leakage_audit")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", choices=["v1", "v2"], default="v1")
    a = p.parse_args()
    cfg = load_config(version=a.version)
    dirs = dataset_dirs(a.version)
    syn = dirs["synthetic"]
    out = dirs["validation"] / "v1" if a.version == "v1" else dirs["validation"]
    man = read_json(syn / "split_manifest.json")
    fpf, tpf = pq.ParquetFile(syn / "traffic_features.parquet"), pq.ParquetFile(syn / "traffic_targets.parquet")
    rgs = (10, 11)
    F = pd.concat([fpf.read_row_group(i).to_pandas() for i in rgs])
    T = pd.concat([tpf.read_row_group(i).to_pandas() for i in rgs])
    D = F.merge(T, on=["timestamp", "road_id"])
    lv = cfg["congestion_levels"]
    r = D["target_speed_15min"] / D["free_flow_speed_kph"]
    v1_level = np.where(r >= lv["free"], 0, np.where(r >= lv["light"], 1, np.where(r >= lv["moderate"], 2, 3)))
    m = D["target_congestion_15min"].notna()
    tt = D["length_m"] / D["target_speed_15min"] * 3.6
    cors = {c: float(D[c].astype(float).corr(D["target_speed_15min"], method="spearman"))
            for c in man["feature_columns"] if c in D and D[c].nunique() > 1}
    h = pq.ParquetFile(syn / "historical_traffic.parquet").read_row_group(rgs[0], columns=["queue_length_vehicles", "true_queue_vehicles"]).to_pandas().dropna()

    T2 = pq.read_table(syn / "traffic_targets.parquet", columns=["timestamp", "target_speed_15min", "target_congestion_15min"]).to_pandas()
    F2 = pq.read_table(syn / "traffic_features.parquet", columns=["speed_kph", "speed_hist_same_slot", "free_flow_speed_kph"]).to_pandas()
    X = pd.concat([T2, F2], axis=1)
    per = {}
    for k in ("train", "validation", "test"):
        lo, hi = pd.Timestamp(man[k]["start"]), pd.Timestamp(man[k]["end"])
        g = X[(X["timestamp"] >= lo) & (X["timestamp"] <= hi)].dropna(subset=["target_speed_15min"])
        per[k] = {"rows_with_target": int(len(g)),
                  "v1_congestion_level_share": {str(int(i)): float(v) for i, v in g["target_congestion_15min"].value_counts(normalize=True).sort_index().items()},
                  "mae_persistence_kph": float((g["speed_kph"] - g["target_speed_15min"]).abs().mean()),
                  "mae_same_slot_history_kph": float((g["speed_hist_same_slot"] - g["target_speed_15min"]).abs().mean()),
                  "mae_free_flow_speed_kph": float((g["free_flow_speed_kph"] - g["target_speed_15min"]).abs().mean()),
                  "target_speed_std_kph": float(g["target_speed_15min"].std())}
    rep = {
        "dataset_version": a.version, "sample": f"row groups {rgs} (days {rgs[0] + 1}-{rgs[1] + 1}) for association checks; all rows for per-split statistics",
        "n_feature_columns": len(man["feature_columns"]), "n_target_columns": len(man["target_columns"]), "key_columns": ["timestamp", "road_id"],
        "feature_columns": man["feature_columns"], "target_columns": man["target_columns"],
        "derived_target_travel_time_max_rel_diff": float(np.nanmax(np.abs(D["target_travel_time_15min"] / tt - 1))),
        "derived_target_congestion_agreement": float((v1_level[m] == D.loc[m, "target_congestion_15min"].astype(int)).mean()),
        "spearman_with_target_speed_15min": dict(sorted(cors.items(), key=lambda kv: -abs(kv[1]))),
        "observed_queue_minus_true_queue_max_abs": float(np.abs(h["queue_length_vehicles"] - h["true_queue_vehicles"]).max()),
        "per_split": per,
        "interpretation": [
            "target_travel_time_15min and target_congestion_15min are deterministic functions of target_speed_15min (and static length / free-flow speed); they are not independent prediction tasks.",
            "queue_length_vehicles / queue_vehicles is the simulator queue rounded to 0.01 with only missingness applied: a noiseless privileged signal no real sensor provides.",
            "A static feature (free_flow_speed_kph) whose rank correlation with the target is close to 1 means the target is dominated by between-road differences, not by congestion dynamics.",
        ],
    }
    write_json(out / "leakage_audit.json", rep)
    LOG.info("Wrote %s", out / "leakage_audit.json")


if __name__ == "__main__":
    main()
