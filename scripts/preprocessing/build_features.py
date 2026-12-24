"""Build leakage-safe ML features, future targets and the chronological split.

Inputs : datasets/synthetic[/v2]/historical_traffic.parquet
         datasets/processed/road_edges.parquet (adjacency for neighbour features)
         datasets/synthetic/v2/road_attributes_v2.parquet (V2 only: V2 capacity, junction control)
Outputs: datasets/synthetic[/v2]/traffic_features.parquet
         datasets/synthetic[/v2]/traffic_targets.parquet
         datasets/synthetic[/v2]/split_manifest.json

Usage: python scripts/preprocessing/build_features.py [--version v1|v2]   (default v1, unchanged behaviour)

Leakage rules (verified by scripts/validation/validate_datasets.py):
* every feature at time t uses observations at times <= t only,
* the same-slot historical average uses strictly earlier days only,
* targets at t use observations at t+h only (h = 1, 3, 6 intervals) and are
  null when the future observation is missing, the road is closed, or t+h is
  beyond the dataset,
* splits are by whole timestamps (all roads of a timestamp share a split) and
  the last ``boundary_gap_intervals`` of the train and validation periods are
  excluded so that no target crosses into the next split,
* simulator-internal columns (inflow/outflow, running vehicles, true queue)
  are never used as features.
"""

from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import scipy.sparse as sp

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import PROCESSED, dataset_dirs, get_logger, load_config, write_json  # noqa: E402

LOG = get_logger("build_features")

OBS_COLS = ["avg_speed_kph", "flow_vph", "queue_length_vehicles", "volume_capacity_ratio",
            "travel_time_sec", "congestion_level"]
CTX_COLS = ["incident_active", "road_closed", "rain_intensity", "is_peak_hour", "is_weekend", "day_of_week"]
# V2 only: sensor-age feature and noise-free simulator truth / five-class label used for targets
V2_COLS = ["observation_age_intervals", "true_speed_kph", "congestion_class"]
CLASS_CODES = {"free": 0, "light": 1, "moderate": 2, "heavy": 3, "severe": 4}  # 'closed' and 'unknown' -> null


def load_matrices(path: Path, extra: list[str] | None = None) -> tuple[pd.DatetimeIndex, np.ndarray, dict[str, np.ndarray]]:
    """Read the long table row group by row group into [T, N] float32 matrices."""
    pf = pq.ParquetFile(path)
    road_ids = None
    ts_parts: list[np.ndarray] = []
    cols = OBS_COLS + CTX_COLS + (extra or [])
    parts: dict[str, list[np.ndarray]] = {c: [] for c in cols}
    for rg in range(pf.num_row_groups):
        tbl = pf.read_row_group(rg, columns=["timestamp", "road_id"] + cols)
        df = tbl.to_pandas()
        ts = df["timestamp"].drop_duplicates()
        n_t = len(ts)
        n_e = len(df) // n_t
        rid = df["road_id"].to_numpy()[:n_e].astype(str)
        if road_ids is None:
            road_ids = rid
        elif not np.array_equal(rid, road_ids):
            raise ValueError("road order differs between row groups")
        if not np.array_equal(df["road_id"].to_numpy().astype(str).reshape(n_t, n_e), np.tile(road_ids, (n_t, 1))):
            raise ValueError("table is not ordered by (timestamp, road)")
        ts_parts.append(ts.to_numpy())
        for c in cols:
            col = df[c].map(CLASS_CODES) if c == "congestion_class" else df[c]
            parts[c].append(pd.to_numeric(col, errors="coerce").to_numpy(dtype=np.float32, na_value=np.nan).reshape(n_t, n_e))
    timestamps = pd.DatetimeIndex(np.concatenate(ts_parts))
    mats = {c: np.concatenate(v, axis=0) for c, v in parts.items()}
    return timestamps, road_ids, mats


def neighbour_matrices(road_ids: np.ndarray) -> tuple[sp.csr_matrix, sp.csr_matrix]:
    """Upstream (edges ending where e starts) and downstream (edges starting where e ends) adjacency."""
    edges = pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "source_node", "target_node"])
    edges = edges.set_index("road_id").loc[road_ids]
    src = edges["source_node"].to_numpy()
    tgt = edges["target_node"].to_numpy()
    n = len(road_ids)
    up_r, up_c, dn_r, dn_c = [], [], [], []
    by_target: dict[int, list[int]] = {}
    by_source: dict[int, list[int]] = {}
    for i in range(n):
        by_target.setdefault(int(tgt[i]), []).append(i)
        by_source.setdefault(int(src[i]), []).append(i)
    for i in range(n):
        for j in by_target.get(int(src[i]), []):
            if not (src[j] == tgt[i]):  # skip the reverse direction of the same road (U-turn)
                up_r.append(i); up_c.append(j)
        for j in by_source.get(int(tgt[i]), []):
            if not (tgt[j] == src[i]):
                dn_r.append(i); dn_c.append(j)
    up = sp.csr_matrix((np.ones(len(up_r), np.float32), (up_r, up_c)), shape=(n, n))
    dn = sp.csr_matrix((np.ones(len(dn_r), np.float32), (dn_r, dn_c)), shape=(n, n))
    return up, dn


def neighbour_mean(values: np.ndarray, adj: sp.csr_matrix) -> np.ndarray:
    """NaN-aware mean of neighbour values for every [t, e]."""
    valid = ~np.isnan(values)
    s = (adj @ np.where(valid, values, 0.0).T).T
    c = (adj @ valid.astype(np.float32).T).T
    return np.divide(s, c, out=np.full_like(s, np.nan, dtype=np.float32), where=c > 0).astype(np.float32)


def shift(m: np.ndarray, k: int) -> np.ndarray:
    """Positive k: value from k intervals in the past; negative k: from the future."""
    out = np.full_like(m, np.nan)
    if k > 0:
        out[k:] = m[:-k]
    elif k < 0:
        out[:k] = m[-k:]
    else:
        out[:] = m
    return out


def rolling_past_mean(m: np.ndarray, window: int) -> np.ndarray:
    """Mean over [t-window+1, t] ignoring NaN (causal)."""
    valid = ~np.isnan(m)
    cs = np.cumsum(np.where(valid, m, 0.0), axis=0, dtype=np.float64)
    cc = np.cumsum(valid, axis=0, dtype=np.float64)
    cs_prev = np.vstack([np.zeros((window, m.shape[1])), cs[:-window]])
    cc_prev = np.vstack([np.zeros((window, m.shape[1])), cc[:-window]])
    s, c = cs - cs_prev, cc - cc_prev
    return np.divide(s, c, out=np.full(m.shape, np.nan), where=c > 0).astype(np.float32)


def same_slot_history(m: np.ndarray, ipd: int, is_weekend_day: np.ndarray) -> np.ndarray:
    """Mean of the same time-of-day slot over strictly earlier days of the same day type."""
    days = m.shape[0] // ipd
    cube = m.reshape(days, ipd, -1)
    out = np.full_like(cube, np.nan)
    for d in range(days):
        prev = [p for p in range(d) if is_weekend_day[p] == is_weekend_day[d]]
        if prev:
            with warnings.catch_warnings():  # all-missing slots legitimately yield NaN
                warnings.simplefilter("ignore", category=RuntimeWarning)
                out[d] = np.nanmean(cube[prev], axis=0)
    return out.reshape(m.shape)


def build(cfg: dict, version: str = "v1", data_dir: Path | None = None) -> dict:
    out_dir = data_dir or dataset_dirs(version)["synthetic"]
    is_v2 = version != "v1"
    src = out_dir / "historical_traffic.parquet"
    if not src.exists():
        raise FileNotFoundError(f"{src} missing - run scripts/generation/generate_traffic.py --version {version} first")
    ts, road_ids, M = load_matrices(src, V2_COLS if is_v2 else None)
    T, N = M["avg_speed_kph"].shape
    interval_min = int((ts[1] - ts[0]).total_seconds() // 60)
    ipd = 24 * 60 // interval_min
    days = T // ipd
    LOG.info("Loaded %d timestamps x %d roads (%d days)", T, N, days)

    edges = pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "free_flow_speed_kph", "capacity_vph", "lanes", "length_m", "highway_class"]).set_index("road_id").loc[road_ids]
    ffs = edges["free_flow_speed_kph"].to_numpy(np.float32)
    speed = M["avg_speed_kph"]
    speed_ratio = speed / ffs
    up, dn = neighbour_matrices(road_ids)
    LOG.info("Neighbour links: %d upstream, %d downstream", up.nnz, dn.nnz)

    minute_of_day = (ts.hour * 60 + ts.minute).to_numpy()
    ang = 2 * np.pi * minute_of_day / 1440.0
    is_weekend_day = M["is_weekend"][::ipd, 0].astype(bool)

    feats: dict[str, np.ndarray] = {
        "speed_kph": speed,
        "speed_ratio": speed_ratio,
        "flow_vph": M["flow_vph"],
        "queue_vehicles": M["queue_length_vehicles"],
        "capacity_utilization": M["volume_capacity_ratio"],
        "speed_lag_5min": shift(speed, 1),
        "speed_lag_10min": shift(speed, 2),
        "speed_lag_15min": shift(speed, 3),
        "flow_lag_5min": shift(M["flow_vph"], 1),
        "speed_roll_mean_15min": rolling_past_mean(speed, 3),
        "speed_roll_mean_60min": rolling_past_mean(speed, 12),
        "speed_hist_same_slot": same_slot_history(speed, ipd, is_weekend_day),
        "upstream_speed_ratio_mean": neighbour_mean(speed_ratio, up),
        "downstream_speed_ratio_mean": neighbour_mean(speed_ratio, dn),
        "downstream_queue_mean": neighbour_mean(M["queue_length_vehicles"], dn),
        "incident_active": M["incident_active"],
        "road_closed": M["road_closed"],
        "rain_intensity": M["rain_intensity"],
        "is_observation_missing": np.isnan(speed).astype(np.float32) * (1 - M["road_closed"]),
    }
    if is_v2:
        feats["observation_age_intervals"] = M["observation_age_intervals"]
    targets = {
        "target_speed_5min": shift(speed, -cfg["ml"]["horizons_intervals"]["speed_5min"]),
        "target_speed_15min": shift(speed, -cfg["ml"]["horizons_intervals"]["speed_15min"]),
        "target_speed_30min": shift(speed, -cfg["ml"]["horizons_intervals"]["speed_30min"]),
        "target_travel_time_15min": shift(M["travel_time_sec"], -3),
        "target_congestion_15min": shift(M["congestion_level"], -3),
    }
    if is_v2:
        # five-class physical label (configured congestion_levels_v2) and the noise-free simulator speed;
        # the latter is an evaluation target only - it is never observable in reality
        targets["target_congestion_class_15min"] = shift(M["congestion_class"], -3)
        targets["target_true_speed_15min"] = shift(M["true_speed_kph"], -3)

    out_f = out_dir / "traffic_features.parquet"
    out_t = out_dir / "traffic_targets.parquet"
    wf = wt = None
    static = {
        "free_flow_speed_kph": ffs, "capacity_vph": edges["capacity_vph"].to_numpy(np.float32),
        "lanes": edges["lanes"].to_numpy(np.int8), "length_m": edges["length_m"].to_numpy(np.float32),
    }
    if is_v2:
        att = pd.read_parquet(out_dir / "road_attributes_v2.parquet").set_index("road_id").loc[road_ids]
        static["capacity_vph"] = att["capacity_v2_vph"].to_numpy(np.float32)
        ctl = {c: i for i, c in enumerate(["junction_connector", "midblock", "unsignalized", "potentially_signalized", "signalized"])}
        static["control_type_code"] = att["control_type"].map(ctl).to_numpy(np.int8)
        static["is_junction_connector"] = att["is_junction_connector"].to_numpy(bool)
    hw_codes = {h: i for i, h in enumerate(sorted(edges["highway_class"].astype(str).unique()))}
    road_type_code = edges["highway_class"].astype(str).map(hw_codes).to_numpy(np.int8)
    for d in range(days):
        sl = slice(d * ipd, (d + 1) * ipd)
        base = {"timestamp": np.repeat(ts[sl], N), "road_id": np.tile(road_ids, ipd)}
        fdf = pd.DataFrame({
            **base,
            **{k: v[sl].ravel().astype(np.float32) for k, v in feats.items()},
            "hour_sin": np.repeat(np.sin(ang[sl]), N).astype(np.float32),
            "hour_cos": np.repeat(np.cos(ang[sl]), N).astype(np.float32),
            "day_of_week": M["day_of_week"][sl].ravel().astype(np.int8),
            "is_weekend": M["is_weekend"][sl].ravel().astype(bool),
            "is_peak_hour": M["is_peak_hour"][sl].ravel().astype(bool),
            "road_type_code": np.tile(road_type_code, ipd),
            **{k: np.tile(v, ipd) for k, v in static.items()},
        })
        tdf = pd.DataFrame({**base, **{k: v[sl].ravel().astype(np.float32) for k, v in targets.items()}})
        for c in ("target_congestion_15min", "target_congestion_class_15min"):
            if c in tdf:
                tdf[c] = pd.array(tdf[c].to_numpy(), dtype="Float32").astype("Int8")
        tf, tt = pa.Table.from_pandas(fdf, preserve_index=False), pa.Table.from_pandas(tdf, preserve_index=False)
        if wf is None:
            wf = pq.ParquetWriter(out_f, tf.schema, compression="zstd")
            wt = pq.ParquetWriter(out_t, tt.schema, compression="zstd")
        wf.write_table(tf)
        wt.write_table(tt)
    wf.close()
    wt.close()

    # ---------------- chronological split manifest -----------------------
    mcfg = cfg["ml"]
    gap = mcfg["boundary_gap_intervals"]
    if mcfg["train_days"] + mcfg["validation_days"] + mcfg["test_days"] != days:
        raise ValueError(f"split days do not add up to {days}")
    b1 = mcfg["train_days"] * ipd
    b2 = b1 + mcfg["validation_days"] * ipd

    def span(lo: int, hi: int) -> dict:
        return {"start": str(ts[lo]), "end": str(ts[hi - 1]), "n_timestamps": hi - lo, "n_rows": (hi - lo) * N}

    manifest = {
        "unit": "timestamp (all roads of a timestamp belong to the same split)",
        "interval_minutes": interval_min,
        "max_horizon_intervals": max(mcfg["horizons_intervals"].values()),
        "boundary_gap_intervals": gap,
        "train": span(0, b1 - gap),
        "train_gap_excluded": span(b1 - gap, b1),
        "validation": span(b1, b2 - gap),
        "validation_gap_excluded": span(b2 - gap, b2),
        "test": span(b2, T),
        "notes": [
            "Rows whose target is null (missing future observation, closure, or beyond dataset end) are dropped per target at training time.",
            "Features of the first rows of validation/test use past observations from the previous split; this is legitimate (information available at prediction time).",
            "speed_hist_same_slot uses strictly earlier days only; it is null on the first day of each day type.",
        ],
        "feature_columns": [c for c in pq.read_schema(out_f).names if c not in ("timestamp", "road_id")],
        "target_columns": list(targets.keys()),
        "excluded_simulator_internal_columns": ["inflow_5min", "outflow_5min", "running_vehicles", "occupancy_start_vehicles", "true_queue_vehicles"],
    }
    if is_v2:  # V1 manifest content is kept byte-identical to Phase 1
        manifest["excluded_simulator_internal_columns"] += ["true_speed_kph", "true_travel_time_sec", "running_time_sec", "signal_delay_sec",
                                                            "queue_delay_sec", "true_travel_time_index", "true_standstill", "true_congestion_class"]
        manifest["derived_targets"] = {
            "target_travel_time_15min": "deterministic: length_m / target_speed_15min x 3.6 (same information as target_speed_15min)",
            "target_congestion_15min": "V1 four-level threshold function of target_speed_15min / free_flow_speed_kph (kept for V1 comparability)",
            "target_congestion_class_15min": "five-class label (congestion_levels_v2) of the observed speed ratio 15 min ahead; closed/unknown -> null",
            "target_true_speed_15min": "noise-free simulator speed 15 min ahead; evaluation only, never observable in reality",
        }
        manifest["dataset_version"] = version
    write_json(out_dir / "split_manifest.json", manifest)
    LOG.info("Wrote features (%s) and targets (%s)", out_f.name, out_t.name)
    return manifest


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", choices=["v1", "v2", "v2.1"], default="v1")
    p.add_argument("--data-dir", type=Path, default=None,
                   help="read historical_traffic.parquet from and write the features to this directory instead of the dataset "
                        "directory (used to check reproducibility in a scratch copy)")
    a = p.parse_args()
    build(load_config(version=a.version), a.version, a.data_dir)


if __name__ == "__main__":
    main()
