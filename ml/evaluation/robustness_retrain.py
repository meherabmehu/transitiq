"""Issue 13 follow-up: XGBoost trained on the signal-jitter TRAIN days, evaluated on jitter and canonical test days.

Experimental only (never served). Same features, hyper-parameters, subsample size and seed as ml/training/train.py.
    python ml/evaluation/robustness_retrain.py   ->  ml/evaluation/results/robustness_retrain.json
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402

from ml.evaluation import metrics as M  # noqa: E402
from ml.features import dataset as D  # noqa: E402
from ml.training.train import RESULTS, SEED, TRAIN_SUBSAMPLE, baseline_predictions, fit_xgb, train_profiles  # noqa: E402


def score(ds: D.Dataset, models: dict, label: str) -> dict:
    feats = D.model_features()
    prof = train_profiles(ds, ds.split_mask("train"))
    test = ds.split_mask("test")
    out = {}
    for h in D.HORIZONS:
        y = ds.cols[D.TARGET_COL[h]]
        base = baseline_predictions(ds, prof, h)
        rows = test & ~np.isnan(y)
        for v in base.values():
            rows &= ~np.isnan(v)
        res = {n: M.reg(v[rows] - y[rows]) for n, v in base.items()}
        p = np.clip(models[h].predict(ds.matrix(h, rows, feats)), 0.5, ds.cols["free_flow_speed_kph"][rows] * 1.1)
        res[label] = M.reg(p - y[rows])
        out[f"{h}min"] = res
    return out


def main() -> None:
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    jit = D.load(D.JITTER_DIR, with_derived_targets=False)
    feats = D.model_features()
    models = {}
    for h in D.HORIZONS:
        y = jit.cols[D.TARGET_COL[h]]
        tr = np.where(jit.split_mask("train") & ~np.isnan(y))[0]
        sub = np.sort(rng.choice(tr, size=min(TRAIN_SUBSAMPLE, len(tr)), replace=False))
        models[h] = fit_xgb(jit.matrix(h, sub, feats), y[sub], SEED)
        print(time.strftime("%H:%M:%S"), f"fitted {h} min", flush=True)
    label = "xgboost_trained_on_jitter_train_EXPERIMENTAL"
    res = {"synthetic": True, "note": "experimental, never served; train = jitter days 1-21 (600k-row subsample)",
           "jitter_test": score(jit, models, label)}
    del jit
    can = D.load(D.CANONICAL_DIR, with_derived_targets=False)
    res["canonical_test"] = score(can, models, label)
    res["runtime_s"] = round(time.time() - t0, 1)
    G.write_text((RESULTS / "robustness_retrain.json"), json.dumps(res, indent=2))
    print(json.dumps({c: {h: {n: m["mae"] for n, m in v.items()} for h, v in res[c].items()}
                      for c in ("jitter_test", "canonical_test")}, indent=1))


if __name__ == "__main__":
    main()
