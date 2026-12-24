"""Residual profiles of the served speed model for error injection in routing experiments.

    python ml/evaluation/residual_profiles.py   ->  ml/evaluation/results/residual_profiles.json

Residual = predicted - observed target speed (km/h; positive = speed over-predicted). Test days 26-30 only,
junction connectors excluded. Conditions: canonical (V2.1), jitter (datasets/synthetic/v2_1_exp_signal_jitter),
incident (canonical rows with incident_active at t), missing_20pct and delayed_10min (canonical test rows degraded
as in ml/evaluation/robustness.py, same seed 7). Spatial correlation: Pearson correlation of residual series of
directly adjacent evaluated roads (datasets/derived/road_adjacency.parquet), compared with random road pairs.
SYNTHETIC data.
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
sys.path.insert(0, str(REPO / "backend"))

from ml import guard as G  # noqa: E402
from ml.evaluation.robustness import degrade, load_models  # noqa: E402
from ml.features import dataset as D  # noqa: E402

OUT = REPO / "ml" / "evaluation" / "results" / "residual_profiles.json"
QS = (1, 5, 10, 25, 50, 75, 90, 95, 99)
TEST_DAYS = (24, 30)   # day 25 loaded only to provide t-2 values for the delayed-sensor condition


def residuals(ds: D.Dataset, meta: dict, models: dict, h: int, rows: np.ndarray) -> np.ndarray:
    """Full-layout residual array (NaN outside ``rows``)."""
    y = ds.cols[D.TARGET_COL[h]]
    r = rows & ~np.isnan(y)
    out = np.full(ds.n_rows, np.nan, np.float32)
    X = ds.matrix(h, r, meta["feature_order"])
    p = np.clip(np.asarray(models[h].predict(X), np.float32), 0.5, ds.cols["free_flow_speed_kph"][r] * 1.1)
    out[r] = p - y[r]
    return out


def profile(res: np.ndarray) -> dict:
    x = res[~np.isnan(res)].astype(np.float64)
    return {"n": int(len(x)), "mean_bias": round(float(x.mean()), 4), "mae": round(float(np.abs(x).mean()), 4),
            "std": round(float(x.std()), 4), "quantiles": {f"q{q:02d}": round(float(v), 4) for q, v in zip(QS, np.percentile(x, QS))}}


def spatial(ds: D.Dataset, res: np.ndarray, rng) -> dict:
    N = ds.n_edges
    R = res.reshape(-1, N)
    eval_roads = ~ds.cols["is_junction_connector"][:N].astype(bool)
    e_of = {r: i for i, r in enumerate(ds.road_ids)}
    adj = pd.read_parquet(REPO / "datasets" / "derived" / "road_adjacency.parquet", columns=["road_id", "neighbor_road_id"])
    pairs = {tuple(sorted((e_of[a], e_of[b]))) for a, b in zip(adj["road_id"], adj["neighbor_road_id"])
             if a in e_of and b in e_of and eval_roads[e_of[a]] and eval_roads[e_of[b]] and a != b}

    def corr(i, j):
        a, b = R[:, i], R[:, j]
        m = ~np.isnan(a) & ~np.isnan(b)
        return float(np.corrcoef(a[m], b[m])[0, 1]) if m.sum() > 50 else np.nan
    c_adj = np.array([corr(i, j) for i, j in pairs])
    idx = np.where(eval_roads)[0]
    rnd = [tuple(rng.choice(idx, 2, replace=False)) for _ in range(len(pairs))]
    c_rnd = np.array([corr(i, j) for i, j in rnd if tuple(sorted((i, j))) not in pairs])
    lag1 = []
    for e in idx:
        a = R[:, e]
        m = ~np.isnan(a[1:]) & ~np.isnan(a[:-1])
        if m.sum() > 50:
            lag1.append(np.corrcoef(a[1:][m], a[:-1][m])[0, 1])
    s = lambda v: {"n_pairs": int(np.isfinite(v).sum()), "mean": round(float(np.nanmean(v)), 4),  # noqa: E731
                   "median": round(float(np.nanmedian(v)), 4), "q25": round(float(np.nanpercentile(v, 25)), 4),
                   "q75": round(float(np.nanpercentile(v, 75)), 4)}
    return {"adjacent_pairs": s(c_adj), "random_pairs_reference": s(c_rnd),
            "temporal_lag1_autocorrelation_per_road": s(np.array(lag1)),
            "definition": "Pearson correlation over test intervals of the residual series of two roads; adjacent = "
                          "direct upstream/downstream movement in road_adjacency.parquet with both roads non-connector"}


def main() -> None:
    t0 = time.time()
    meta, models = load_models()
    rng = np.random.default_rng(7)
    out = {"synthetic": True, "model_version": meta["model_version"], "residual_definition": "predicted - observed (km/h)",
           "quantiles": list(QS), "test_days": "2026-09-26 .. 2026-09-30", "horizons": {}, "spatial_correlation": {}}
    can = D.load(D.CANONICAL_DIR, with_derived_targets=False, days=TEST_DAYS)
    test = can.split_mask("test")
    deg = {"missing_20pct": degrade(can, test, "missing", rng), "delayed_10min": degrade(can, test, "delayed", rng)}
    res_can = {}
    for h in D.HORIZONS:
        r = residuals(can, meta, models, h, test)
        res_can[h] = r
        out["horizons"][f"{h}min"] = {"canonical": profile(r),
                                      "incident": profile(np.where(can.cols["incident_active"] > 0, r, np.nan))}
        for name, ov in deg.items():
            saved = {k: can.cols[k] for k in ov}
            can.cols.update(ov)
            can.cols.pop(f"_hist_target_{h}", None)
            out["horizons"][f"{h}min"][name] = profile(residuals(can, meta, models, h, test))
            can.cols.update(saved)
        print(f"{h} min canonical done", flush=True)
    for h in (15,):
        out["spatial_correlation"][f"canonical_{h}min"] = spatial(can, res_can[h], rng)
    del can, deg
    jit = D.load(D.JITTER_DIR, with_derived_targets=False, days=TEST_DAYS)
    jt = jit.split_mask("test")
    for h in D.HORIZONS:
        r = residuals(jit, meta, models, h, jt)
        out["horizons"][f"{h}min"]["jitter"] = profile(r)
        if h == 15:
            out["spatial_correlation"]["jitter_15min"] = spatial(jit, r, rng)
    out["runtime_s"] = round(time.time() - t0, 1)
    G.write_json(OUT, out)
    print(json.dumps({h: {c: (v["mean_bias"], v["mae"], v["n"]) for c, v in m.items()} for h, m in out["horizons"].items()}))


if __name__ == "__main__":
    main()
