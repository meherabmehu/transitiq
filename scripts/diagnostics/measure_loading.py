"""Measure load time and in-memory size of the main Phase 2 inputs (for docs/phase_2_handoff.md §25-26).

Output: datasets/validation/v2_1/loading_performance.json
Usage:  python scripts/diagnostics/measure_loading.py [--version v2.1] [--repeats 3]
"""

from __future__ import annotations

import argparse
import platform
import sys
import time
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, PROCESSED, dataset_dirs, get_logger, write_json  # noqa: E402

LOG = get_logger("measure_loading")
TRAFFIC_COLS = ["timestamp", "road_id", "avg_speed_kph", "flow_vph", "travel_time_sec", "congestion_class",
                "observation_age_intervals", "incident_active", "road_closed", "rain_intensity"]


def timed(fn, repeats: int):
    best, obj = None, None
    for _ in range(repeats):
        t0 = time.perf_counter()
        obj = fn()
        dt = time.perf_counter() - t0
        best = dt if best is None else min(best, dt)
    mb = float(obj.memory_usage(deep=True).sum() / 2**20) if isinstance(obj, pd.DataFrame) else None
    return round(best, 3), (round(mb, 1) if mb is not None else None), (len(obj) if hasattr(obj, "__len__") else None)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"])
    p.add_argument("--repeats", type=int, default=3)
    a = p.parse_args()
    d = dataset_dirs(a.version)
    syn = d["synthetic"]
    cases = {
        "road_edges.parquet (all columns)": lambda: pd.read_parquet(PROCESSED / "road_edges.parquet"),
        "road_nodes.parquet": lambda: pd.read_parquet(PROCESSED / "road_nodes.parquet"),
        "road_attributes_v2.parquet": lambda: pd.read_parquet(syn / "road_attributes_v2.parquet"),
        "candidate_paths.parquet": lambda: pd.read_parquet(syn / "candidate_paths.parquet"),
        "alternative_paths.parquet": lambda: pd.read_parquet(DATASETS / "derived" / "alternative_paths.parquet"),
        "hospitals.parquet": lambda: pd.read_parquet(DATASETS / "supplementary" / "hospitals.parquet"),
        "road_dependencies.parquet": lambda: pd.read_parquet(DATASETS / "derived" / "road_dependencies.parquet"),
        "historical_traffic, one day (row group), 10 columns": lambda: pq.ParquetFile(syn / "historical_traffic.parquet").read_row_group(27, columns=TRAFFIC_COLS).to_pandas(),
        "historical_traffic, 30 days, 10 columns": lambda: pq.read_table(syn / "historical_traffic.parquet", columns=TRAFFIC_COLS).to_pandas(),
        "traffic_features, one day (row group), all columns": lambda: pq.ParquetFile(syn / "traffic_features.parquet").read_row_group(27).to_pandas(),
    }
    res = {}
    for name, fn in cases.items():
        try:
            sec, mb, rows = timed(fn, a.repeats if "30 days" not in name else 1)
            res[name] = {"seconds_best": sec, "memory_mb": mb, "rows": rows}
            LOG.info("%s: %.3f s, %s MB, %s rows", name, sec, mb, rows)
        except FileNotFoundError as e:
            res[name] = {"missing": str(e)}
    write_json(d["validation"] / "loading_performance.json", {
        "dataset_version": a.version, "machine": {"python": platform.python_version(), "platform": platform.platform(),
                                                  "processor": platform.processor()},
        "note": "best of repeated warm reads (the 30-day read once); memory = pandas deep memory_usage of the loaded frame",
        "results": res})


if __name__ == "__main__":
    main()
