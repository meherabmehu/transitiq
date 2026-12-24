"""Memory-light row samples with extended operational features (Phase 2B hardening ablations).

Reads one day row group at a time (plus the previous day's last hour and the next day's first 30 min), computes the
extended features on [288, N] matrices, and keeps only the requested rows. Every extended feature uses data at
times <= t of the dataset being read (or the training days only, for the static history feature), i.e. it is
available at prediction time:

  speed_trend_15min            speed_kph - speed_lag_15min
  speed_lag5_minus_lag10       speed_lag_5min - speed_lag_10min
  speed_roll_std_60min         std of observed speed over t-11..t (NaN-aware)
  ratio_min_downstream / ratio_min_upstream   minimum speed ratio of direct downstream / upstream roads at t
  n_congested_neighbours       direct neighbours with speed ratio < 0.5 at t
  neighbour_incident           any direct neighbour with incident_active at t
  incident_capacity_multiplier capacity multiplier of the active incident on the road (1 = none; incident log,
                               known instantly like incident_active - optimistic)
  missing_share_60min          share of missing observations of the road over t-11..t
  rain_roll_60min              mean rain intensity over t-11..t
  network_mean_ratio           mean observed speed ratio over all non-connector roads at t (demand proxy)
  network_ratio_trend_15min    network_mean_ratio(t) - network_mean_ratio(t-3)
  hist_congestion_frequency    share of training-day intervals with observed speed ratio < 0.5 (static, train only)
  speed_hist_target_slot_{5,15,30}, speed_hist_target_minus_current_{5,15,30}   as in ml/features/dataset.py
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from ml.features.dataset import HORIZONS, REPO, operational_features

IPD = 288
NEW_FEATURES = ["speed_trend_15min", "speed_lag5_minus_lag10", "speed_roll_std_60min", "ratio_min_downstream",
                "ratio_min_upstream", "n_congested_neighbours", "neighbour_incident", "incident_capacity_multiplier",
                "missing_share_60min", "rain_roll_60min", "network_mean_ratio", "network_ratio_trend_15min",
                "hist_congestion_frequency"]
TARGETS = ["target_speed_5min", "target_speed_15min", "target_speed_30min", "target_congestion_15min"]
GROUPS = {
    "same_slot_history": ["speed_hist_same_slot", "speed_hist_target_slot", "speed_hist_target_minus_current"],
    "time_of_day_calendar": ["hour_sin", "hour_cos", "is_peak_hour", "day_of_week", "is_weekend"],
    "road_identity_static": ["road_type_code", "free_flow_speed_kph", "capacity_vph", "lanes", "length_m", "control_type_code"],
    "current_dynamics": ["speed_kph", "speed_ratio", "flow_vph", "speed_lag_5min", "speed_lag_10min", "speed_lag_15min",
                         "flow_lag_5min", "speed_roll_mean_15min", "speed_roll_mean_60min"],
    "neighbours": ["upstream_speed_ratio_mean", "downstream_speed_ratio_mean"],
    "context_quality": ["incident_active", "road_closed", "rain_intensity", "is_observation_missing", "observation_age_intervals"],
}


def neighbours(road_ids: np.ndarray) -> tuple[list[np.ndarray], list[np.ndarray]]:
    e_of = {r: i for i, r in enumerate(road_ids)}
    adj = pd.read_parquet(REPO / "datasets" / "derived" / "road_adjacency.parquet",
                          columns=["road_id", "neighbor_road_id", "is_upstream", "is_downstream"])
    up: list[list[int]] = [[] for _ in road_ids]
    dn: list[list[int]] = [[] for _ in road_ids]
    for a, b, u, d in adj.itertuples(index=False):
        if a in e_of and b in e_of:
            (up if u else dn)[e_of[a]].append(e_of[b]) if (u or d) else None
    return [np.array(x, int) for x in up], [np.array(x, int) for x in dn]


def _rolling(cur: np.ndarray, prev: np.ndarray | None, w: int, fn) -> np.ndarray:
    full = np.vstack([prev[-(w - 1):] if prev is not None else np.full((w - 1, cur.shape[1]), np.nan), cur])
    win = np.lib.stride_tricks.sliding_window_view(full, w, axis=0)   # [T, N, w]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        return fn(win, axis=2).astype(np.float32)


def incident_multiplier(data_dir: Path, road_ids: np.ndarray, start: pd.Timestamp, n_intervals: int) -> np.ndarray:
    """[T, N] capacity multiplier of active incidents (1 = none, 0 = closure)."""
    m = np.ones((n_intervals, len(road_ids)), np.float32)
    p = data_dir / "incidents.parquet"
    if not p.is_file():
        return m
    inc = pd.read_parquet(p, columns=["road_id", "start_time", "end_time", "capacity_multiplier"])
    e_of = {r: i for i, r in enumerate(road_ids)}
    for r, s, e, cm in inc.itertuples(index=False):
        if r not in e_of:
            continue
        a = max(0, int((s - start) // pd.Timedelta(minutes=5)))
        b = min(n_intervals, int((e - start) // pd.Timedelta(minutes=5)))
        m[a:b, e_of[r]] = np.minimum(m[a:b, e_of[r]], cm)
    return m


def congestion_frequency(fpf: pq.ParquetFile, train_days: int, n_edges: int) -> np.ndarray:
    s, c = np.zeros(n_edges), np.zeros(n_edges)
    for d in range(train_days):
        r = fpf.read_row_group(d, columns=["speed_ratio"]).column(0).to_numpy(zero_copy_only=False).astype(float).reshape(-1, n_edges)
        s += np.nansum(r < 0.5, axis=0)
        c += np.sum(~np.isnan(r), axis=0)
    return (s / np.maximum(c, 1)).astype(np.float32)


def sample(data_dir: Path, days: list[int], rows_per_day: int | None, seed: int, train_days: int = 21,
           with_events: Path | None = None) -> pd.DataFrame:
    """Rows of ``days`` (non-connector; ``rows_per_day`` random rows with a 15-min target, or all rows if None)."""
    data_dir = Path(data_dir)
    fpf = pq.ParquetFile(data_dir / "traffic_features.parquet")
    tpf = pq.ParquetFile(data_dir / "traffic_targets.parquet")
    head = fpf.read_row_group(0, columns=["timestamp", "road_id", "is_junction_connector"]).to_pandas()
    N = int((head["timestamp"] == head["timestamp"].iloc[0]).sum())
    road_ids = head["road_id"].to_numpy()[:N]
    conn = head["is_junction_connector"].to_numpy(bool)[:N]
    start = head["timestamp"].iloc[0]
    up, dn = neighbours(road_ids)
    nb = [np.unique(np.r_[u, d]) for u, d in zip(up, dn)]
    freq = congestion_frequency(fpf, train_days, N)
    n_days = fpf.num_row_groups
    inc_m = incident_multiplier(data_dir, road_ids, start, n_days * IPD)
    feats = operational_features()
    cols = list(dict.fromkeys(feats))
    rng = np.random.default_rng(seed)
    ev = None
    if with_events is not None and Path(with_events).is_file():
        ev = pd.read_parquet(with_events, columns=["timestamp", "road_id", "congestion_within_5min", "congestion_within_15min"])
    out = []

    def mats(rg: int, cs: list[str]) -> dict[str, np.ndarray]:
        t = fpf.read_row_group(rg, columns=cs)
        return {c: t.column(c).to_numpy(zero_copy_only=False).astype(np.float32).reshape(-1, N) for c in cs}

    for d in days:
        F = mats(d, cols)
        P = mats(d - 1, ["speed_kph", "is_observation_missing", "rain_intensity", "speed_ratio"]) if d > 0 else None
        nxt = mats(d + 1, ["speed_hist_same_slot"])["speed_hist_same_slot"][:6] if d + 1 < n_days else np.full((6, N), np.nan, np.float32)
        tt = tpf.read_row_group(d, columns=TARGETS)
        T = {c: tt.column(c).to_pandas().astype("float32").to_numpy(na_value=np.nan).reshape(-1, N) for c in TARGETS}
        sp, ratio = F["speed_kph"], F["speed_ratio"]
        X = dict(F)
        X["speed_trend_15min"] = sp - F["speed_lag_15min"]
        X["speed_lag5_minus_lag10"] = F["speed_lag_5min"] - F["speed_lag_10min"]
        X["speed_roll_std_60min"] = _rolling(sp, P["speed_kph"] if P else None, 12, np.nanstd)
        X["missing_share_60min"] = _rolling(F["is_observation_missing"], P["is_observation_missing"] if P else None, 12, np.nanmean)
        X["rain_roll_60min"] = _rolling(F["rain_intensity"], P["rain_intensity"] if P else None, 12, np.nanmean)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            X["ratio_min_downstream"] = np.stack([np.nanmin(ratio[:, x], axis=1) if len(x) else np.full(IPD, np.nan) for x in dn], 1)
            X["ratio_min_upstream"] = np.stack([np.nanmin(ratio[:, x], axis=1) if len(x) else np.full(IPD, np.nan) for x in up], 1)
            X["n_congested_neighbours"] = np.stack([(ratio[:, x] < 0.5).sum(1) if len(x) else np.zeros(IPD) for x in nb], 1)
            X["neighbour_incident"] = np.stack([(F["incident_active"][:, x] > 0).any(1) if len(x) else np.zeros(IPD, bool) for x in nb], 1)
            net = np.nanmean(ratio[:, ~conn], axis=1)
            prev_net = np.nanmean(P["speed_ratio"][:, ~conn], axis=1)[-3:] if P else np.full(3, np.nan)
        X["incident_capacity_multiplier"] = inc_m[d * IPD:(d + 1) * IPD]
        X["network_mean_ratio"] = np.repeat(net[:, None], N, 1)
        X["network_ratio_trend_15min"] = np.repeat((net - np.r_[prev_net, net][:IPD])[:, None], N, 1)
        X["hist_congestion_frequency"] = np.repeat(freq[None, :], IPD, 0)
        hist = np.vstack([F["speed_hist_same_slot"], nxt])
        for h, k in HORIZONS.items():
            X[f"speed_hist_target_slot_{h}"] = hist[k:k + IPD]
            X[f"speed_hist_target_minus_current_{h}"] = hist[k:k + IPD] - F["speed_hist_same_slot"]
        X.update(T)
        if ev is not None:
            day_ts = start + pd.Timedelta(days=d)
            e = ev[(ev["timestamp"] >= day_ts - pd.Timedelta(minutes=5)) & (ev["timestamp"] < day_ts + pd.Timedelta(days=1))]
            iv = ((e["timestamp"] - day_ts) // pd.Timedelta(minutes=5)).to_numpy()
            ei = e["road_id"].map({r: i for i, r in enumerate(road_ids)}).to_numpy()
            w15 = np.full((IPD + 1, N), np.nan, np.float32)
            w5 = np.full((IPD + 1, N), np.nan, np.float32)
            w15[iv + 1, ei] = e["congestion_within_15min"].to_numpy(dtype=float, na_value=np.nan)
            w5[iv + 1, ei] = e["congestion_within_5min"].to_numpy(dtype=float, na_value=np.nan)
            X["evt_congestion_within_15min"] = w15[1:]
            X["evt_state_now"] = w5[:IPD]            # state(t) = within_5min(t-1)
        keep = np.tile(~conn, (IPD, 1))
        if rows_per_day is not None:
            cand = np.flatnonzero(keep & ~np.isnan(T["target_speed_15min"]))
            sel = np.sort(rng.choice(cand, size=min(rows_per_day, len(cand)), replace=False))
        else:
            sel = np.flatnonzero(keep)
        df = pd.DataFrame({c: np.asarray(v).reshape(-1)[sel].astype(np.float32) for c, v in X.items()})
        df["day"] = np.int16(d)
        df["interval"] = (d * IPD + sel // N).astype(np.int32)
        df["edge"] = (sel % N).astype(np.int16)
        out.append(df)
        del F, P, X, T
    return pd.concat(out, ignore_index=True)


def columns_for(feature_set: list[str], horizon: int) -> list[str]:
    """Map generic derived names to the horizon-specific columns of a sample."""
    m = {"speed_hist_target_slot": f"speed_hist_target_slot_{horizon}",
         "speed_hist_target_minus_current": f"speed_hist_target_minus_current_{horizon}"}
    return [m.get(f, f) for f in feature_set]
