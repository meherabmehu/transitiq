"""Congestion-event targets for an experimental jitter dataset (same rules as the canonical derived targets).

Reuses level_codes / hysteresis / thresholds of scripts/preprocessing/build_congestion_events.py (imported, not
modified) and writes ONLY into the experimental dataset directory:
    python ml/data/build_jitter_event_targets.py [--data-dir datasets/synthetic/v2_1_exp_signal_jitter]
Output: <data-dir>/congestion_event_targets.parquet with timestamp, road_id, congestion_within_{5,15,30}min,
event_state (true-state hysteresis; evaluation labels only, never inputs).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402
from scripts.preprocessing.build_congestion_events import EXIT, HORIZONS, hysteresis, level_codes  # noqa: E402


def build(data_dir: Path) -> pd.DataFrame:
    cols = ["true_speed_kph", "free_flow_speed_kph", "true_standstill", "road_closed"]
    pf = pq.ParquetFile(Path(data_dir) / "historical_traffic.parquet")
    head = pf.read_row_group(0, columns=["timestamp", "road_id", "is_junction_connector"]).to_pandas()
    N = int((head["timestamp"] == head["timestamp"].iloc[0]).sum())
    road_ids = head["road_id"].to_numpy()[:N]
    keep = ~head["is_junction_connector"].to_numpy(bool)[:N]
    t_start = head["timestamp"].iloc[0]
    M = {c: [] for c in cols}
    for rg in range(pf.num_row_groups):   # [T, N] matrices, interval x sim_edge_index row order
        t = pf.read_row_group(rg, columns=cols)
        for c in cols:
            M[c].append(t.column(c).to_numpy(zero_copy_only=False).astype(np.float32).reshape(-1, N))
    M = {c: np.vstack(v) for c, v in M.items()}
    T = M["true_speed_kph"].shape[0]
    r = (M["true_speed_kph"] / M["free_flow_speed_kph"]).astype(float)
    closed = M["road_closed"] > 0
    lv = level_codes(r, M["true_standstill"] > 0, closed)
    state = np.zeros((T, N), bool)
    for e in np.where(keep)[0]:
        state[:, e] = hysteresis((lv[:, e] >= 2) & (lv[:, e] <= 3), (r[:, e] >= EXIT) & ~closed[:, e])
    ek = np.where(keep)[0]
    tg = pd.DataFrame({"timestamp": np.repeat(pd.date_range(t_start, periods=T, freq="5min"), len(ek)),
                       "road_id": np.tile(road_ids[ek], T), "event_state": state[:, ek].ravel()})
    for name, h in HORIZONS.items():
        fut = np.zeros((T, len(ek)), bool)
        for k in range(1, h + 1):
            fut[:-k] |= state[k:, ek]
        col = pd.array(fut.ravel(), dtype="boolean")
        col[np.repeat(np.arange(T) >= T - h, len(ek))] = pd.NA   # future beyond the dataset
        tg[f"congestion_within_{name}"] = col
    tg["usage"] = "target_only_never_an_input"
    return tg


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", type=Path, default=REPO / "datasets" / "synthetic" / "v2_1_exp_signal_jitter")
    a = p.parse_args()
    out = G.check_write_path(a.data_dir / "congestion_event_targets.parquet")
    tg = build(a.data_dir)
    tg.to_parquet(out, index=False)
    print(f"{len(tg)} rows, event-state share {tg['event_state'].mean():.4f}, written {out}")


if __name__ == "__main__":
    main()
