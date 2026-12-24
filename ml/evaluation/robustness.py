"""Issue 13 robustness: canonical-trained served models and baselines on shifted / degraded test conditions.

Run from the repository root after ml/training/train.py and the jitter dataset build:
    python ml/evaluation/robustness.py
Output: ml/evaluation/results/robustness_results.json (every number of docs/ml/issue13_robustness_report.md)

Conditions (test days 26-30, connectors excluded, identical rows for all predictors within a condition):
  canonical_test             V2.1 test split
  jitter_test                datasets/synthetic/v2_1_exp_signal_jitter test split (same demand / incidents / rain /
                             sensor masks, per-day perturbed signal timing). Models are NOT retrained; baselines use
                             the history of the dataset being evaluated (what an operator would have).
  incident rows              incident_active at t (both datasets)
  rain rows                  rain_intensity > 0 at t
  highest-demand test day    test day with the most generated trips (network_state); the test period contains
                             no configured demand events (all six are on days 1-21)
  missing_sensor_20pct       20 % of test rows: current observation and 5-min lag removed (age >= 1)
  delayed_sensor_10min_30pct 30 % of roads: every observation arrives 10 min late (values from t-2, age + 2)
Data are SYNTHETIC.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402
sys.path.insert(0, str(REPO / "backend"))

from ml.evaluation import metrics as M  # noqa: E402
from ml.features import dataset as D  # noqa: E402
from ml.training.train import ARTIFACTS, baseline_predictions, train_profiles  # noqa: E402

OUT = REPO / "ml" / "evaluation" / "results" / "robustness_results.json"
SEED = 7


def load_models() -> tuple[dict, dict]:
    from app.services.prediction import _Ridge, _Xgb

    meta = json.loads((ARTIFACTS / "metadata.json").read_text(encoding="utf-8"))
    models = {}
    for h, hm in meta["horizons"].items():
        t = hm.get("model_type")
        if t == "xgboost_ubj":
            models[int(h)] = _Xgb(ARTIFACTS / hm["file"])
        elif t == "ridge_json":
            models[int(h)] = _Ridge(json.loads((ARTIFACTS / hm["file"]).read_text(encoding="utf-8")))
        elif t == "sklearn_joblib":
            import joblib
            models[int(h)] = joblib.load(ARTIFACTS / hm["file"])
    return meta, models


def degrade(ds: D.Dataset, rows: np.ndarray, mode: str, rng) -> dict[str, np.ndarray]:
    """Overrides (full layout) of observation features for the selected rows."""
    c = ds.cols
    ov = {k: c[k].copy() for k in ("speed_kph", "speed_ratio", "flow_vph", "speed_lag_5min", "speed_lag_10min",
                                   "speed_lag_15min", "flow_lag_5min", "is_observation_missing", "observation_age_intervals",
                                   "speed_roll_mean_15min", "speed_roll_mean_60min")}
    if mode == "missing":
        hit = rows & (rng.random(ds.n_rows) < 0.2)
        for k in ("speed_kph", "speed_ratio", "flow_vph", "speed_lag_5min", "flow_lag_5min"):
            ov[k][hit] = np.nan
        ov["is_observation_missing"][hit] = 1.0
        ov["observation_age_intervals"][hit] = np.maximum(ov["observation_age_intervals"][hit], 1)
        ov["speed_roll_mean_15min"][hit] = np.where(np.isnan(c["speed_lag_10min"][hit]), np.nan, c["speed_lag_10min"][hit])
    elif mode == "delayed":
        roads = rng.random(ds.n_edges) < 0.3
        hit = rows & np.tile(roads, ds.n_intervals)
        lag2 = lambda a: ds.shift_rows(a, -2)  # noqa: E731  value at t-2
        ov["speed_kph"][hit] = c["speed_lag_10min"][hit]
        ov["speed_ratio"][hit] = lag2(c["speed_ratio"])[hit]
        ov["flow_vph"][hit] = lag2(c["flow_vph"])[hit]
        ov["speed_lag_5min"][hit] = c["speed_lag_15min"][hit]
        ov["speed_lag_10min"][hit] = lag2(c["speed_lag_10min"])[hit]
        ov["speed_lag_15min"][hit] = lag2(c["speed_lag_15min"])[hit]
        ov["flow_lag_5min"][hit] = lag2(c["flow_lag_5min"])[hit]
        ov["is_observation_missing"][hit] = 1.0
        ov["observation_age_intervals"][hit] = ov["observation_age_intervals"][hit] + 2
        ov["speed_roll_mean_15min"][hit] = lag2(c["speed_roll_mean_15min"])[hit]
        ov["speed_roll_mean_60min"][hit] = lag2(c["speed_roll_mean_60min"])[hit]
    return ov


def evaluate(ds: D.Dataset, meta: dict, models: dict, overrides: dict | None = None, subset: np.ndarray | None = None,
             prof: dict | None = None) -> dict:
    feats = meta["feature_order"]
    test = ds.split_mask("test")
    if subset is not None:
        test &= subset
    prof = prof or train_profiles(ds, ds.split_mask("train"))
    saved = {}
    if overrides:
        for k, v in overrides.items():
            saved[k], ds.cols[k] = ds.cols[k], v
    try:
        out = {}
        for h in D.HORIZONS:
            y = ds.cols[D.TARGET_COL[h]]
            base = baseline_predictions(ds, prof, h)
            rows = test & ~np.isnan(y)
            for v in base.values():
                rows &= ~np.isnan(v)
            P = {k: v[rows] for k, v in base.items()}
            sel = meta["horizons"][str(h)]["selected"]
            if h in models:
                X = ds.matrix(h, rows, feats)
                P[f"served:{sel}"] = np.clip(np.asarray(models[h].predict(X), np.float32), 0.5, ds.cols["free_flow_speed_kph"][rows] * 1.1)
            else:
                P[f"served:{sel}"] = P[sel]
            out[f"{h}min"] = {n: M.reg(p - y[rows]) for n, p in P.items()}
            # conformal 90 % interval coverage of the served predictor (validation-fitted half widths)
            q = meta["horizons"][str(h)]["intervals"]["90pct"]
            r = ds.cols["speed_ratio"][rows]
            g = np.full(len(r), 4)
            for i, (lo, hi) in enumerate(((0.75, 9.0), (0.5, 0.75), (0.3, 0.5), (-1.0, 0.3))):
                g[(r >= lo) & (r < hi)] = i
            hw = np.array([q[str(i)] for i in range(5)])[g]
            p = P[f"served:{sel}"]
            out[f"{h}min"]["served_90pct_interval_coverage"] = round(float(((y[rows] >= p - hw) & (y[rows] <= p + hw)).mean()), 4)
    finally:
        for k, v in saved.items():
            ds.cols[k] = v
    return out


def aliasing_profile(ds: D.Dataset) -> dict:
    """Mean |speed(t+k) - speed(t)|, k = 1..6, daytime 08-20 on test days, connectors excluded (as ml_readiness)."""
    N = ds.n_edges
    S = ds.cols["speed_kph"].reshape(-1, N)[:, ~ds.cols["is_junction_connector"][:N].astype(bool)]
    hrs = ds.timestamps.hour.to_numpy()
    t_ok = (ds.timestamps >= pd.Timestamp(ds.split_manifest["test"]["start"])) & (hrs >= 8) & (hrs < 20)
    idx = np.where(t_ok)[0]
    idx = idx[idx + 6 < len(S)]
    return {f"lag_{k}": round(float(np.nanmean(np.abs(S[idx + k] - S[idx]))), 4) for k in range(1, 7)}


def main() -> None:
    t0 = time.time()
    meta, models = load_models()
    rng = np.random.default_rng(SEED)
    res = {"model_version": meta["model_version"], "synthetic": True, "seed": SEED, "conditions": {}}
    can = D.load(D.CANONICAL_DIR, with_derived_targets=False)
    prof_c = train_profiles(can, can.split_mask("train"))
    res["conditions"]["canonical_test"] = evaluate(can, meta, models, prof=prof_c)
    res["conditions"]["canonical_incident_rows"] = evaluate(can, meta, models, subset=can.cols["incident_active"] > 0, prof=prof_c)
    res["conditions"]["canonical_rain_rows"] = evaluate(can, meta, models, subset=can.cols["rain_intensity"] > 0, prof=prof_c)
    ns = pd.read_parquet(D.CANONICAL_DIR / "network_state.parquet", columns=["timestamp", "trips_generated_interval"])
    trips = ns.groupby(ns["timestamp"].dt.date)["trips_generated_interval"].sum()
    test_days = trips[trips.index >= pd.Timestamp(can.split_manifest["test"]["start"]).date()]
    top = test_days.idxmax()
    res["highest_demand_test_day"] = {"date": str(top), "trips": float(test_days.max()),
                                      "test_day_trips": {str(k): float(v) for k, v in test_days.items()}}
    day_mask = np.repeat(np.array([t.date() == top for t in can.timestamps]), can.n_edges)
    res["conditions"]["canonical_highest_demand_test_day"] = evaluate(can, meta, models, subset=day_mask, prof=prof_c)
    test = can.split_mask("test")
    res["conditions"]["missing_sensor_20pct"] = evaluate(can, meta, models, overrides=degrade(can, test, "missing", rng), prof=prof_c)
    res["conditions"]["delayed_sensor_10min_30pct_roads"] = evaluate(can, meta, models, overrides=degrade(can, test, "delayed", rng), prof=prof_c)
    res["aliasing_canonical_test_daytime"] = aliasing_profile(can)
    del can
    if (D.JITTER_DIR / "traffic_features.parquet").is_file():
        jit = D.load(D.JITTER_DIR, with_derived_targets=False)
        res["conditions"]["jitter_test"] = evaluate(jit, meta, models)
        res["conditions"]["jitter_incident_rows"] = evaluate(jit, meta, models, subset=jit.cols["incident_active"] > 0)
        res["aliasing_jitter_test_daytime"] = aliasing_profile(jit)
    else:
        res["jitter"] = "jitter dataset missing - run ml/data/generate_signal_jitter.py"
    # deterioration summary: MAE ratio vs canonical test
    summ = {}
    base = res["conditions"]["canonical_test"]
    for cond, r in res["conditions"].items():
        summ[cond] = {h: {n: (round(v["mae"] / base[h][n]["mae"], 3) if isinstance(v, dict) and v and n in base[h] else None)
                          for n, v in r[h].items() if isinstance(v, dict)} for h in r}
    res["mae_ratio_vs_canonical_test"] = summ
    res["runtime_s"] = round(time.time() - t0, 1)
    G.write_text(OUT, json.dumps(res, indent=2, default=str))
    print(json.dumps({c: {h: {n: v["mae"] for n, v in r[h].items() if isinstance(v, dict)} for h in r}
                      for c, r in res["conditions"].items()}, indent=1))


if __name__ == "__main__":
    main()
