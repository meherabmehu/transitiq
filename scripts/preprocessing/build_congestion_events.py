"""Phase 1.6 congestion events and alert targets (section 18), from a synthetic dataset's ground truth.

Alert level of a road at an interval (true speed ratio r = true_speed / free_flow_speed):
  Closed   road_closed (kept separate from congestion severity)
  Critical r < 0.15 or true_standstill
  Warning  0.15 <= r < 0.30
  Watch    0.30 <= r < 0.50
  Normal   r >= 0.50
  Unknown  observable data missing at that interval (the level itself is still computed from ground truth;
           the column observed_level is Unknown when the observation is missing)
Hysteresis (event state): an event starts after 2 consecutive intervals at Warning or worse and ends after
2 consecutive intervals at Watch or better (r >= 0.35 exit threshold, 0.05 dead band). Junction connectors excluded.

Outputs
  datasets/derived/congestion_events.parquet          one row per event
  datasets/derived/congestion_event_targets.parquet   per (road, timestamp) future labels; NEVER use as inputs
  datasets/derived/congestion_events_summary.json

Usage: python scripts/preprocessing/build_congestion_events.py [--version v2.1]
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

LOG = get_logger("congestion_events")
DER = DATASETS / "derived"
LEVELS = ["Normal", "Watch", "Warning", "Critical", "Closed", "Unknown"]
WATCH, WARNING, CRITICAL, EXIT = 0.50, 0.30, 0.15, 0.35
ENTER_N, EXIT_N = 2, 2
HORIZONS = {"5min": 1, "15min": 3, "30min": 6}


def level_codes(r: np.ndarray, standstill: np.ndarray, closed: np.ndarray) -> np.ndarray:
    lv = np.where(r < CRITICAL, 3, np.where(r < WARNING, 2, np.where(r < WATCH, 1, 0)))
    lv = np.where(standstill, 3, lv)
    return np.where(closed, 4, lv).astype(np.int8)


def hysteresis(bad: np.ndarray, good: np.ndarray) -> np.ndarray:
    """Event state per interval for one road (bad = Warning or worse, good = r >= EXIT and not closed)."""
    state = np.zeros(len(bad), bool)
    on, run_b, run_g, start = False, 0, 0, 0
    for i in range(len(bad)):
        run_b = run_b + 1 if bad[i] else 0
        run_g = run_g + 1 if good[i] else 0
        if not on and run_b >= ENTER_N:
            on, start = True, i - ENTER_N + 1
            state[start:i + 1] = True
        elif on and run_g >= EXIT_N:
            on = False
            state[i - EXIT_N + 1:i + 1] = False
        elif on:
            state[i] = True
    return state


def recovery(lv: np.ndarray, end: int) -> float | None:
    """Minutes from the event end until the level is back to Normal (None if not within the series)."""
    nz = np.where(lv[end:] == 0)[0]
    return float(nz[0] * 5) if len(nz) else None


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"])
    a = p.parse_args()
    version = a.version if (dataset_dirs(a.version)["synthetic"] / "historical_traffic.parquet").exists() else "v2"
    syn = dataset_dirs(version)["synthetic"]
    cols = ["timestamp", "road_id", "true_speed_kph", "free_flow_speed_kph", "true_standstill", "road_closed", "true_queue_vehicles",
            "incident_active", "is_peak_hour", "data_quality_flag", "is_junction_connector"]
    df = pq.read_table(syn / "historical_traffic.parquet", columns=cols).to_pandas()
    df = df[~df["is_junction_connector"]].sort_values(["road_id", "timestamp"]).reset_index(drop=True)
    r = (df["true_speed_kph"] / df["free_flow_speed_kph"]).astype(float).to_numpy()
    closed = df["road_closed"].fillna(False).to_numpy(bool)
    lv = level_codes(r, df["true_standstill"].fillna(False).to_numpy(bool), closed)
    df["true_level"] = pd.Categorical.from_codes(lv, LEVELS)
    missing = df["data_quality_flag"].astype(str).ne("ok").to_numpy()
    df["observed_level"] = pd.Categorical.from_codes(np.where(missing, 5, lv).astype(np.int8), LEVELS)
    inc = pd.read_parquet(syn / "incidents.parquet")
    events, states = [], np.zeros(len(df), bool)
    for road, g in df.groupby("road_id", sort=False):
        ix = g.index.to_numpy()
        rr = r[ix]
        bad = (lv[ix] >= 2) & (lv[ix] <= 3)
        good = (rr >= EXIT) & ~closed[ix]
        st = hysteresis(bad, good)
        states[ix] = st
        # contiguous runs of the event state
        d = np.diff(np.r_[0, st.astype(int), 0])
        starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
        ri = inc[inc["road_id"] == road]
        for s, e in zip(starts, ends):
            seg = g.iloc[s:e]
            t0, t1 = seg["timestamp"].iloc[0], seg["timestamp"].iloc[-1] + pd.Timedelta(minutes=5)
            hit = ri[(ri["start_time"] < t1) & (ri["end_time"] > t0 - pd.Timedelta(minutes=30))]
            onset = seg["true_queue_vehicles"].iloc[:3].diff().max() if len(seg) > 1 else 0.0
            events.append({"event_id": f"{road}@{t0.strftime('%Y%m%d%H%M')}", "road_id": road, "event_start": t0, "event_end": t1,
                           "duration_minutes": int((e - s) * 5), "maximum_severity": LEVELS[int(lv[ix][s:e].max())],
                           "minimum_speed": float(seg["true_speed_kph"].min()), "minimum_speed_ratio": float(rr[s:e].min()),
                           "maximum_queue": float(seg["true_queue_vehicles"].max()),
                           "incident_id": ";".join(hit["incident_id"].astype(str)) if len(hit) else None,
                           "incident_associated": bool(len(hit)), "peak_period": bool(seg["is_peak_hour"].iloc[0]),
                           "data_quality": "complete" if seg["data_quality_flag"].astype(str).eq("ok").all() else "partially_missing",
                           "queue_growth_first_15min_veh": float(onset) if pd.notna(onset) else 0.0,
                           "sudden_onset": bool(s > 0 and lv[ix][s - 1] == 0), "closure_overlap": bool(closed[ix][s:e].any()),
                           "recovery_minutes_to_normal": recovery(lv[ix], e)})
    ev = pd.DataFrame(events)
    if len(ev):
        ev = ev.sort_values(["road_id", "event_start"]).reset_index(drop=True)
        prev_end = ev.groupby("road_id")["event_end"].shift()
        ev["minutes_since_previous_event"] = (ev["event_start"] - prev_end).dt.total_seconds() / 60
        ev["repeated_within_60min"] = ev["minutes_since_previous_event"] <= 60
    df["event_state"] = states
    # future labels (per road, shifted within the road series; timestamps are contiguous per road)
    tg = df[["timestamp", "road_id"]].copy()
    grp = df.groupby("road_id", sort=False)
    est = pd.Series(states, index=df.index)
    crit = pd.Series(lv == 3, index=df.index)
    for name, h in HORIZONS.items():
        fut = pd.concat([grp["event_state"].shift(-k) for k in range(1, h + 1)], axis=1)
        tg[f"congestion_within_{name}"] = fut.any(axis=1).where(fut.notna().all(axis=1)).astype("boolean")
    futc = pd.concat([crit.groupby(df["road_id"]).shift(-k) for k in range(1, 4)], axis=1)
    tg["heavy_onset_within_15min"] = ((~crit) & futc.any(axis=1)).where(futc.notna().all(axis=1)).astype("boolean")
    fute = pd.concat([est.groupby(df["road_id"]).shift(-k) for k in range(1, 4)], axis=1)
    tg["recovery_within_15min"] = (est & (fute == False).any(axis=1)).where(est & fute.notna().all(axis=1)).astype("boolean")  # noqa: E712
    tg["level_now_true"] = df["true_level"]
    tg["level_now_observed"] = df["observed_level"]
    tg["level_plus_15min_true"] = grp["true_level"].shift(-3)
    split = read_json(syn / "split_manifest.json")
    ts = tg["timestamp"]
    tg["split"] = np.select([ts <= pd.Timestamp(split["train"]["end"]),
                             (ts >= pd.Timestamp(split["validation"]["start"])) & (ts <= pd.Timestamp(split["validation"]["end"])),
                             ts >= pd.Timestamp(split["test"]["start"])], ["train", "validation", "test"], "gap_excluded")
    tg["usage"] = "target_only_never_an_input"
    DER.mkdir(parents=True, exist_ok=True)
    ev.to_parquet(DER / "congestion_events.parquet", index=False)
    tg.to_parquet(DER / "congestion_event_targets.parquet", index=False)
    switches = int((df.groupby("road_id")["true_level"].apply(lambda s: (s.astype(str) != s.astype(str).shift()).sum() - 1)).sum())
    ev_switches = int(len(ev) * 2)
    summ = {"version": version, "rows": len(tg), "roads": int(df["road_id"].nunique()), "events": len(ev),
            "thresholds": {"watch": WATCH, "warning": WARNING, "critical": CRITICAL, "exit": EXIT, "enter_intervals": ENTER_N, "exit_intervals": EXIT_N},
            "level_distribution_true": df["true_level"].value_counts(normalize=True).round(4).to_dict(),
            "raw_level_switches": switches, "event_state_switches": ev_switches,
            "switch_reduction_by_hysteresis": round(1 - ev_switches / max(switches, 1), 4),
            "events_by_severity": ev["maximum_severity"].value_counts().to_dict() if len(ev) else {},
            "incident_associated_share": float(ev["incident_associated"].mean()) if len(ev) else None,
            "median_duration_min": float(ev["duration_minutes"].median()) if len(ev) else None,
            "label_positive_rate": {c: float(tg[c].mean()) for c in tg.columns if c.startswith(("congestion_within", "heavy_onset", "recovery_within"))},
            "future_alert_schema": "datasets/scenarios/result_schemas.json#congestion_alert_results (empty until predictions exist)"}
    write_json(DER / "congestion_events_summary.json", summ)
    LOG.info("events %d; %s", len(ev), {k: summ[k] for k in ("switch_reduction_by_hysteresis", "incident_associated_share", "median_duration_min")})


if __name__ == "__main__":
    main()
