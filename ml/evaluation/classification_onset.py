"""15-min congestion classification restricted to rows NOT already in a true congestion event at t (new onsets).

Most positives of congestion_within_15min are rows already inside an event (hysteresis keeps events long), which
makes the all-rows scores look near perfect. This script re-scores the stored test thresholds (chosen on validation
by ml/training/train.py) on the onset-relevant subset.
    python ml/evaluation/classification_onset.py   ->  ml/evaluation/results/classification_onset.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402
sys.path.insert(0, str(REPO / "backend"))

from ml.evaluation import metrics as M  # noqa: E402
from ml.features import dataset as D  # noqa: E402
from ml.training.train import ARTIFACTS, RESULTS, persistence  # noqa: E402


def main() -> None:
    import joblib

    from app.services.prediction import _Xgb

    res = json.loads((RESULTS / "prediction_results.json").read_text(encoding="utf-8"))["classification_15min"]["test"]
    meta = json.loads((ARTIFACTS / "metadata.json").read_text(encoding="utf-8"))
    ds = D.load(D.CANONICAL_DIR)
    feats = meta["feature_order"]
    lab = ds.cols["evt_congestion_within_15min"]
    state = np.full(ds.n_rows, np.nan, np.float32)
    state[ds.n_edges:] = ds.cols["evt_congestion_within_5min"][:-ds.n_edges]
    rows = ds.split_mask("test") & ~np.isnan(lab) & (state == 0)
    ffs = ds.cols["free_flow_speed_kph"][rows]
    X = ds.matrix(15, rows, feats)
    clf = joblib.load(ARTIFACTS / meta["classifier_15min"]["file"])
    reg = _Xgb(ARTIFACTS / meta["horizons"]["15"]["file"])
    scores = {"hgb_classifier_score": clf.predict_proba(X)[:, 1],
              "persistence_ratio": 1 - persistence(ds)[rows] / ffs,
              "same_slot_target_time_ratio": 1 - ds.feature("speed_hist_target_slot", 15)[rows] / ffs,
              "selected_regression_15min_ratio": 1 - np.clip(reg.predict(X), 0.5, ffs * 1.1) / ffs}
    out = {"subset": "test rows with a label and true event state = 0 at t (not yet congested)",
           "n_rows": int(rows.sum()), "positives": int(lab[rows].sum()),
           "thresholds": "validation-F1 thresholds from prediction_results.json (unchanged)", "scores": {}}
    for n, s in scores.items():
        out["scores"][n] = M.classification(s.astype(np.float32), lab[rows], res[n]["threshold"])
    G.write_text((RESULTS / "classification_onset.json"), json.dumps(out, indent=2))
    print(json.dumps({n: {k: v[k] for k in ("precision", "recall", "f1", "pr_auc_average_precision")} for n, v in out["scores"].items()}))


if __name__ == "__main__":
    main()
