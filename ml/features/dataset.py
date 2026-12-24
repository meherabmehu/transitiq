"""Load a TransitIQ synthetic dataset version for training / evaluation (operational features only).

Row layout of the V2.x feature / target tables: row = interval * n_edges + sim_edge_index (one row group per day).
All arrays returned here keep that full layout (connectors included) so that time shifts are a multiple of
``n_edges``; masks select the evaluated rows (connectors excluded, split, target present).

Derived feature (added in Phase 2B, leakage-audited in ml/training/leakage.py):
  speed_hist_target_slot  value of ``speed_hist_same_slot`` at the TARGET row (t + h): the mean observed speed of the
                          target time-of-day slot over strictly earlier days of the same day type. Known at time t.
  speed_hist_target_minus_current  speed_hist_target_slot - speed_hist_same_slot (expected change by time of day).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[2]
CANONICAL_DIR = REPO / "datasets" / "synthetic" / "v2_1"
JITTER_DIR = REPO / "datasets" / "synthetic" / "v2_1_exp_signal_jitter"
OPERATIONAL_MANIFEST = REPO / "datasets" / "manifests" / "operational_features.json"
SIMULATOR_MANIFEST = REPO / "datasets" / "manifests" / "simulator_features.json"
DERIVED_TARGETS = REPO / "datasets" / "derived" / "congestion_event_targets.parquet"
ROAD_EDGES = REPO / "datasets" / "processed" / "road_edges.parquet"

INTERVALS_PER_DAY = 288
HORIZONS = {5: 1, 15: 3, 30: 6}  # minutes -> intervals
TARGET_COL = {5: "target_speed_5min", 15: "target_speed_15min", 30: "target_speed_30min"}
DERIVED_FEATURES = ["speed_hist_target_slot", "speed_hist_target_minus_current"]
#: columns that must never be model inputs or service outputs (simulator ground truth / privileged state)
SIMULATOR_ONLY = frozenset({
    "queue_vehicles", "capacity_utilization", "downstream_queue_mean", "true_speed_kph", "true_travel_time_sec",
    "true_queue_vehicles", "true_congestion_class", "true_travel_time_index", "true_standstill", "running_time_sec",
    "signal_delay_sec", "queue_delay_sec", "queue_length_vehicles", "volume_capacity_ratio", "occupancy_start_vehicles",
    "running_vehicles", "inflow_5min", "outflow_5min", "target_true_speed_15min",
})
CONTROL_CODES = {0: "junction_connector", 1: "midblock", 2: "unsignalized", 3: "potentially_signalized", 4: "signalized"}


def operational_features() -> list[str]:
    """Operational feature names in manifest order (the explicit model input order, before derived features)."""
    man = json.loads(OPERATIONAL_MANIFEST.read_text(encoding="utf-8"))
    feats = list(man["features"])
    bad = sorted(set(feats) & SIMULATOR_ONLY)
    if bad:
        raise ValueError(f"operational manifest contains simulator-only columns: {bad}")
    return feats


def simulator_only_additions() -> list[str]:
    man = json.loads(SIMULATOR_MANIFEST.read_text(encoding="utf-8"))
    return list(man["simulator_only_additions"])


def model_features() -> list[str]:
    """Explicit input order of every served model: operational manifest order + derived features."""
    return operational_features() + DERIVED_FEATURES


def road_type_names(road_ids: np.ndarray) -> dict[int, str]:
    """road_type_code -> OSM highway class (same coding as build_features: sorted unique classes)."""
    e = pd.read_parquet(ROAD_EDGES, columns=["road_id", "highway_class"]).set_index("road_id").loc[road_ids]
    classes = sorted(e["highway_class"].astype(str).unique())
    return dict(enumerate(classes))


@dataclass
class Dataset:
    data_dir: Path
    n_edges: int
    n_intervals: int
    road_ids: np.ndarray
    timestamps: pd.DatetimeIndex          # per interval
    cols: dict[str, np.ndarray] = field(default_factory=dict)   # full-layout arrays
    split_manifest: dict = field(default_factory=dict)

    @property
    def n_rows(self) -> int:
        return self.n_edges * self.n_intervals

    def interval_index(self) -> np.ndarray:
        return np.repeat(np.arange(self.n_intervals), self.n_edges)

    def edge_index(self) -> np.ndarray:
        return np.tile(np.arange(self.n_edges), self.n_intervals)

    def split_mask(self, split: str) -> np.ndarray:
        """Rows of a split (connectors excluded); uses the split manifest timestamps."""
        m = self.split_manifest[split]
        lo, hi = pd.Timestamp(m["start"]), pd.Timestamp(m["end"])
        t_ok = (self.timestamps >= lo) & (self.timestamps <= hi)
        return np.repeat(t_ok, self.n_edges) & ~self.cols["is_junction_connector"].astype(bool)

    def shift_rows(self, values: np.ndarray, k_intervals: int) -> np.ndarray:
        """Value at interval t + k for every row (NaN beyond the end)."""
        out = np.full(values.shape, np.nan, dtype=np.float32)
        s = k_intervals * self.n_edges
        if s > 0:
            out[:-s] = values[s:]
        elif s < 0:
            out[-s:] = values[:s]
        else:
            out[:] = values
        return out

    def matrix(self, horizon: int, rows: np.ndarray, features: list[str]) -> np.ndarray:
        """Float32 design matrix in the given feature order for the selected rows (bool mask or index array)."""
        out = np.empty((int(rows.sum()) if rows.dtype == bool else len(rows), len(features)), dtype=np.float32)
        for j, f in enumerate(features):
            out[:, j] = self.feature(f, horizon)[rows]
        return out

    def feature(self, name: str, horizon: int) -> np.ndarray:
        if name == "speed_hist_target_slot":
            key = f"_hist_target_{horizon}"
            if key not in self.cols:
                self.cols[key] = self.shift_rows(self.cols["speed_hist_same_slot"], HORIZONS[horizon])
            return self.cols[key]
        if name == "speed_hist_target_minus_current":
            return self.feature("speed_hist_target_slot", horizon) - self.cols["speed_hist_same_slot"]
        return self.cols[name]


def load(data_dir: Path = CANONICAL_DIR, extra_features: list[str] | None = None, with_derived_targets: bool = True) -> Dataset:
    """Read the operational feature columns, speed / congestion targets and evaluation context columns."""
    data_dir = Path(data_dir)
    fpath, tpath = data_dir / "traffic_features.parquet", data_dir / "traffic_targets.parquet"
    for p in (fpath, tpath):
        if not p.is_file():
            raise FileNotFoundError(f"{p} is missing (local-only file; rebuild with scripts/prepare_data.py or "
                                    f"scripts/preprocessing/build_features.py)")
    feats = operational_features() + list(extra_features or [])
    fcols = ["timestamp", "road_id", *dict.fromkeys(feats + ["is_junction_connector"])]
    tcols = ["target_speed_5min", "target_speed_15min", "target_speed_30min", "target_congestion_15min"]
    fpf, tpf = pq.ParquetFile(fpath), pq.ParquetFile(tpath)
    first = fpf.read_row_group(0, columns=["timestamp", "road_id"]).to_pandas()
    ts0 = first["timestamp"]
    n_edges = int((ts0 == ts0.iloc[0]).sum())
    road_ids = first["road_id"].to_numpy()[:n_edges]
    parts: dict[str, list[np.ndarray]] = {c: [] for c in fcols[2:] + tcols}
    stamps = []
    for rg in range(fpf.num_row_groups):
        ft = fpf.read_row_group(rg, columns=fcols)
        tt = tpf.read_row_group(rg, columns=["timestamp", "road_id", *tcols])
        rid = ft.column("road_id").to_numpy()
        if not (rid.reshape(-1, n_edges) == road_ids).all():
            raise ValueError(f"row group {rg}: rows are not in interval x sim_edge_index order")
        if not (tt.column("road_id").to_numpy() == rid).all():
            raise ValueError(f"row group {rg}: targets not aligned with features")
        stamps.append(ft.column("timestamp").to_pandas().to_numpy()[::n_edges])
        for c in fcols[2:]:
            parts[c].append(ft.column(c).to_numpy(zero_copy_only=False).astype(np.float32))
        for c in tcols:
            parts[c].append(tt.column(c).to_pandas().astype("float32").to_numpy(na_value=np.nan))
    cols = {c: np.concatenate(v) for c, v in parts.items()}
    timestamps = pd.DatetimeIndex(np.concatenate(stamps)).tz_localize("UTC").tz_convert("Asia/Dhaka") \
        if pd.DatetimeIndex(np.concatenate(stamps)).tz is None else pd.DatetimeIndex(np.concatenate(stamps))
    ds = Dataset(data_dir, n_edges, len(timestamps), road_ids, timestamps, cols,
                 json.loads((data_dir / "split_manifest.json").read_text(encoding="utf-8")))
    if with_derived_targets:
        attach_event_targets(ds)
    return ds


def attach_event_targets(ds: Dataset, path: Path = DERIVED_TARGETS) -> None:
    """Scatter datasets/derived/congestion_event_targets.parquet (canonical V2.1 only) into the row layout."""
    if not path.is_file() or ds.data_dir.resolve() != CANONICAL_DIR.resolve():
        return
    t = pd.read_parquet(path, columns=["timestamp", "road_id", "congestion_within_5min", "congestion_within_15min",
                                       "congestion_within_30min", "level_now_true"])
    e_of = {r: i for i, r in enumerate(ds.road_ids)}
    t0 = ds.timestamps[0]
    iv = ((t["timestamp"] - t0) // pd.Timedelta(minutes=5)).to_numpy().astype(np.int64)
    idx = iv * ds.n_edges + t["road_id"].map(e_of).to_numpy().astype(np.int64)
    for c in ("congestion_within_5min", "congestion_within_15min", "congestion_within_30min"):
        arr = np.full(ds.n_rows, np.nan, dtype=np.float32)
        arr[idx] = t[c].astype("float32").to_numpy(na_value=np.nan)
        ds.cols[f"evt_{c}"] = arr
    lv = np.full(ds.n_rows, np.nan, dtype=np.float32)
    names = {"Normal": 0, "Watch": 1, "Warning": 2, "Critical": 3, "Closed": 4, "Unknown": 5}
    lv[idx] = t["level_now_true"].astype(str).map(names).astype("float32").to_numpy()
    ds.cols["evt_level_now_true"] = lv
