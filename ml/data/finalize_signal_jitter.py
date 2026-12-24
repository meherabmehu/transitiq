"""Validate and document the experimental signal-jitter dataset (run after generate + build_features).

    python ml/data/finalize_signal_jitter.py
Writes datasets/synthetic/v2_1_exp_signal_jitter/{validation.json, dataset_manifest.json}.
Validation reuses the V2.1 traffic checks of scripts/validation/validate_v2.py (structural, physical, per-edge and
network-wide conservation) and checks that only the signal timing differs from V2.1 (same incidents, demand events,
rain and sensor-missingness pattern).
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402

from ml.data.generate_signal_jitter import DATASET_VERSION as DEFAULT_VERSION, OUT_DIR as DEFAULT_DIR  # noqa: E402

OUT_DIR, DATASET_VERSION = DEFAULT_DIR, DEFAULT_VERSION

CANON = REPO / "datasets" / "synthetic" / "v2_1"
LOCAL_ONLY = ("historical_traffic.parquet", "traffic_features.parquet", "traffic_targets.parquet", "od_demand.parquet",
              "congestion_event_targets.parquet")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def same_as_canonical() -> dict:
    out = {}
    for name in ("incidents.parquet", "demand_events.parquet", "weather.parquet", "demand_zones.parquet"):
        a, b = pd.read_parquet(CANON / name), pd.read_parquet(OUT_DIR / name)
        a, b = a.drop(columns=[c for c in ("scenario_id",) if c in a]), b.drop(columns=[c for c in ("scenario_id",) if c in b])
        out[f"{name}_identical"] = bool(a.reset_index(drop=True).equals(b.reset_index(drop=True)))
    fa, fb = pq.ParquetFile(CANON / "historical_traffic.parquet"), pq.ParquetFile(OUT_DIR / "historical_traffic.parquet")
    same_mask, n, dmean, dabs = 0, 0, [], []
    for rg in range(fa.num_row_groups):
        x = fa.read_row_group(rg, columns=["data_quality_flag", "true_speed_kph"]).to_pandas()
        y = fb.read_row_group(rg, columns=["data_quality_flag", "true_speed_kph"]).to_pandas()
        same_mask += int((x["data_quality_flag"].to_numpy() == y["data_quality_flag"].to_numpy()).sum())
        n += len(x)
        d = y["true_speed_kph"].to_numpy(np.float64) - x["true_speed_kph"].to_numpy(np.float64)
        dmean.append(np.nanmean(d))
        dabs.append(np.nanmean(np.abs(d)))
    out["data_quality_flag_identical_share"] = round(same_mask / n, 6)
    out["true_speed_mean_difference_kph_jitter_minus_canonical"] = round(float(np.mean(dmean)), 4)
    out["true_speed_mean_abs_difference_kph"] = round(float(np.mean(dabs)), 4)
    return out


def main() -> None:
    import argparse

    global OUT_DIR, DATASET_VERSION
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DIR)
    a = ap.parse_args()
    OUT_DIR = G.check_write_path(a.data_dir)
    if OUT_DIR != DEFAULT_DIR.resolve():
        DATASET_VERSION = "v2.1-exp-" + OUT_DIR.name.replace("v2_1_exp_", "").replace("_", "-")
    from scripts.common import load_config
    from scripts.validation import validate_v2 as v

    # process-local: run the V2.1 traffic checks on the experimental directory. validate_traffic also writes
    # OUT/traffic_validation.json, so OUT must point inside the experimental directory (never datasets/validation/**).
    v.SYN = OUT_DIR
    v.OUT = OUT_DIR / "validator_output"
    G.check_write_path(OUT_DIR)
    G.check_write_path(v.OUT)
    v.OUT.mkdir(parents=True, exist_ok=True)
    v.VERSION = DATASET_VERSION
    chk = v.Checks()
    summary = v.validate_traffic(load_config(version="v2.1"), chk)
    checks = chk.of("traffic")
    val = {"dataset_version": DATASET_VERSION, "checks": checks, "all_passed": all(c["passed"] for c in checks),
           "traffic_summary": summary, "relationship_to_v2_1": same_as_canonical()}
    G.write_text((OUT_DIR / "validation.json"), json.dumps(val, indent=2, default=str))
    files = {}
    for p in sorted(OUT_DIR.iterdir()):
        if p.is_file() and p.name != "dataset_manifest.json":
            e = {"bytes": p.stat().st_size, "sha256": sha256(p), "local_only": p.name in LOCAL_ONLY}
            if p.suffix == ".parquet":
                pf = pq.ParquetFile(p)
                e["rows"] = pf.metadata.num_rows
                e["schema"] = {f.name: str(f.type) for f in pf.schema_arrow}
            files[p.name] = e
    jl = json.loads((OUT_DIR / "signal_jitter_log.json").read_text(encoding="utf-8"))
    man = {"dataset_version": DATASET_VERSION, "status": "EXPERIMENTAL - not canonical, never served", "synthetic": True,
           "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "purpose": "Issue 13 robustness check: does prediction skill survive realistic day-to-day signal timing "
                      "variation that breaks the fixed cycle / 5-minute aggregation aliasing of V2.1?",
           "base_dataset": "v2.1 (datasets/synthetic/v2_1), config config/data_pipeline_v2_1.yaml, seed 42",
           "perturbation": json.loads((OUT_DIR / "generation_metadata.json").read_text(encoding="utf-8"))["signal_jitter"],
           "cycle_factors_by_day": [d["cycle_factor"] for d in jl["days"]],
           "commands": [json.loads((OUT_DIR / "generation_metadata.json").read_text(encoding="utf-8"))["command"]
                        + (f" --output-dir datasets/synthetic/{OUT_DIR.name}" if OUT_DIR != DEFAULT_DIR.resolve() else ""),
                        f"python scripts/preprocessing/build_features.py --version v2.1 --data-dir datasets/synthetic/{OUT_DIR.name}",
                        f"python ml/data/build_jitter_event_targets.py --data-dir datasets/synthetic/{OUT_DIR.name}",
                        f"python ml/data/finalize_signal_jitter.py --data-dir datasets/synthetic/{OUT_DIR.name}"],
           "validation": {"file": "validation.json", "all_passed": val["all_passed"]},
           "limitations": ["synthetic; the perturbation is a modelling assumption, not observed Dhaka signal behaviour",
                           "one network-wide cycle factor per day (all junctions share it); offsets differ per junction",
                           "green ratios (capacities) unchanged; only cycle phase vs the 5-min grid changes",
                           "signal_parameters.parquet holds the LAST day's jittered plans; road_attributes_v2 the base plan",
                           "congestion event targets (datasets/derived) are not rebuilt for this dataset"],
           "files": files}
    G.write_text((OUT_DIR / "dataset_manifest.json"), json.dumps(man, indent=2))
    print(json.dumps({"all_passed": val["all_passed"], **val["relationship_to_v2_1"]}, indent=1))


if __name__ == "__main__":
    main()
