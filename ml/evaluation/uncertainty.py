"""Uncertainty methods for the served speed models: coverage and width by horizon and condition.

    python ml/evaluation/uncertainty.py   ->  ml/evaluation/results/uncertainty_results.json

Methods (all fitted on canonical validation days 22-25 or training days; test used once):
  M1 split conformal by current speed-ratio group (5 groups)            - currently served
  M2 split conformal by ratio group x road class (trunk/primary vs other) x incident/stale flag (5 x 2 x 2)
  M3 conformalised quantile regression (CQR): XGBoost quantile model (5 % / 95 %) on the training sample, then a
     validation conformal correction per ratio group
Conditions: canonical test, jitter test (datasets/synthetic/v2_1_exp_signal_jitter), canonical incident rows,
missing_20pct, delayed_10min_30pct_roads (ml/evaluation/onset.py degradations), OOD rows (any input outside the
training-sample 0.1-99.9 % range). Also evaluates the drift monitor of backend/app/services/prediction.py (recent
6-interval MAE > 1.5 x validation MAE) as a detector of jitter-like conditions. Nominal coverage 90 %. SYNTHETIC.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")
import numpy as np  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend"))

from ml import guard as G  # noqa: E402
from ml.evaluation.ablation import RESULTS, SEED, load  # noqa: E402
from ml.evaluation.onset import degrade_sample  # noqa: E402
from ml.features import dataset as D  # noqa: E402
from ml.features import sample as S  # noqa: E402

NOMINAL = 0.9
ART = REPO / "models" / "prediction" / "pred-v2.1-2026.12.24"
BANDS = ((0.75, 9.0), (0.5, 0.75), (0.3, 0.5), (-1.0, 0.3))


def ratio_group(df) -> np.ndarray:
    r = df["speed_ratio"].to_numpy()
    g = np.full(len(r), 4)
    for i, (lo, hi) in enumerate(BANDS):
        g[(r >= lo) & (r < hi)] = i
    return g


def group_m2(df, names: dict) -> np.ndarray:
    major = np.isin(df["road_type_code"].to_numpy(), [k for k, v in names.items() if v in ("trunk", "primary")])
    flag = (df["incident_active"].to_numpy() > 0) | (df["neighbour_incident"].to_numpy() > 0) | (df["observation_age_intervals"].to_numpy() > 0)
    return ratio_group(df) * 4 + major.astype(int) * 2 + flag.astype(int)


def conformal_q(scores: np.ndarray, groups: np.ndarray, n_groups: int, cov: float = NOMINAL, min_n: int = 200) -> np.ndarray:
    allq = np.quantile(scores, min(1, np.ceil((len(scores) + 1) * cov) / len(scores)))
    q = np.full(n_groups, allq)
    for g in range(n_groups):
        s = scores[groups == g]
        if len(s) >= min_n:
            q[g] = np.quantile(s, min(1, np.ceil((len(s) + 1) * cov) / len(s)))
    return q


def summary(lo, hi, y) -> dict:
    ok = ~np.isnan(y) & ~np.isnan(lo)
    cov = float(((y[ok] >= lo[ok]) & (y[ok] <= hi[ok])).mean()) if ok.any() else None
    return {"coverage": None if cov is None else round(cov, 4), "abs_calibration_error": None if cov is None else round(abs(cov - NOMINAL), 4),
            "mean_width_kph": round(float((hi - lo)[ok].mean()), 4) if ok.any() else None, "n": int(ok.sum())}


def pred(bst, df, cols):
    return np.clip(bst.predict(df[cols].to_numpy(np.float32)), 0.5, df["free_flow_speed_kph"].to_numpy() * 1.1)


def main() -> None:
    import xgboost as xgb

    from app.services.prediction import _Xgb

    t0 = time.time()
    rng = np.random.default_rng(SEED)
    meta = json.loads((ART / "metadata.json").read_text(encoding="utf-8"))
    feats = meta["feature_order"]
    import pyarrow.parquet as pq
    rid = pq.ParquetFile(D.CANONICAL_DIR / "traffic_features.parquet").read_row_group(0, columns=["road_id"]).column(0).to_numpy()[:517]
    names = D.road_type_names(rid)
    tr, val = load("canonical_train"), load("canonical_val")
    X_tr_all = tr[S.columns_for(feats, 15)].to_numpy(np.float32)
    lo_r, hi_r = np.nanpercentile(X_tr_all, 0.1, axis=0), np.nanpercentile(X_tr_all, 99.9, axis=0)
    del X_tr_all
    out = {"synthetic": True, "nominal": NOMINAL, "model_version": meta["model_version"],
           "ood_rule": "any input outside the 0.1-99.9 % range of the canonical training sample (NaN ignored)",
           "feature_ranges_training_sample": {f: [round(float(a), 4), round(float(b), 4)] for f, a, b in zip(feats, lo_r, hi_r)},
           "horizons": {}}
    fitted = {}
    for h in (5, 15, 30):   # fit everything on train / validation first
        bst = _Xgb(ART / meta["horizons"][str(h)]["file"])
        cols, tcol = S.columns_for(feats, h), D.TARGET_COL[h]
        v = val[~np.isnan(val[tcol])]
        pv, yv = pred(bst, v, cols), v[tcol].to_numpy()
        res_v = np.abs(pv - yv)
        m = ~np.isnan(tr[tcol].to_numpy())
        qm = xgb.XGBRegressor(objective="reg:quantileerror", quantile_alpha=np.array([0.05, 0.95]), n_estimators=300,
                              max_depth=6, learning_rate=0.08, subsample=0.8, tree_method="hist", n_jobs=2,
                              random_state=SEED).fit(tr.loc[m, cols].to_numpy(np.float32), tr.loc[m, tcol].to_numpy())
        qv = qm.predict(v[cols].to_numpy(np.float32))
        fitted[h] = dict(bst=bst, cols=cols, tcol=tcol, qm=qm, q1=conformal_q(res_v, ratio_group(v), 5),
                         q2=conformal_q(res_v, group_m2(v, names), 20),
                         q3=conformal_q(np.maximum(qv[:, 0] - yv, yv - qv[:, 1]), ratio_group(v), 5))
        out["horizons"][f"{h}min"] = {"half_widths_m1_ratio_group": [round(float(x), 4) for x in fitted[h]["q1"]],
                                      "conformal_correction_m3": [round(float(x), 4) for x in fitted[h]["q3"]], "conditions": {}}
    del tr, val
    conds = {"canonical_test": lambda: load("canonical_test"), "jitter_test": lambda: load("jitter_test"),
             "missing_20pct": lambda: degrade_sample(load("canonical_test"), "missing", rng),
             "delayed_10min_30pct_roads": lambda: degrade_sample(load("canonical_test"), "delayed", rng)}
    for cn, mk in conds.items():
        df = mk()
        for h, F in fitted.items():
            d = df[~np.isnan(df[F["tcol"]])]
            p, y = pred(F["bst"], d, F["cols"]), d[F["tcol"]].to_numpy()
            g1, g2 = ratio_group(d), group_m2(d, names)
            X = d[F["cols"]].to_numpy(np.float32)
            qd = F["qm"].predict(X)
            with np.errstate(invalid="ignore"):
                ood = ((X < lo_r) | (X > hi_r)).any(axis=1)
            del X
            inc = ((d["incident_active"] > 0) | (d["neighbour_incident"] > 0)).to_numpy()
            q1, q2, q3 = F["q1"], F["q2"], F["q3"]
            methods = {"M1_ratio_group_conformal": (p - q1[g1], p + q1[g1]),
                       "M2_ratio_x_roadclass_x_incident_stale_conformal": (p - q2[g2], p + q2[g2]),
                       "M3_cqr_quantile_xgboost": (qd[:, 0] - q3[g1], qd[:, 1] + q3[g1])}
            r = {}
            for mn, (lo, hi) in methods.items():
                lo = np.maximum(lo, 0)
                r[mn] = {"all": summary(lo, hi, y), "incident_rows": summary(lo[inc], hi[inc], y[inc]),
                         "ood_rows": summary(lo[ood], hi[ood], y[ood]), "in_distribution_rows": summary(lo[~ood], hi[~ood], y[~ood])}
            r["ood_share"] = round(float(ood.mean()), 4)
            # drift monitor: rolling MAE over the last 6 issue intervals (all roads) vs 1.5 x validation MAE
            u, inv = np.unique(d["interval"].to_numpy(), return_inverse=True)
            per = np.bincount(inv, np.abs(p - y)) / np.bincount(inv)
            roll = np.convolve(per, np.ones(6) / 6, mode="valid")
            ref = float(meta["horizons"][str(h)]["validation_mae_common_rows"])
            r["drift_monitor_flag_rate"] = round(float((roll > 1.5 * ref).mean()), 4)
            out["horizons"][f"{h}min"]["conditions"][cn] = r
            print(time.strftime("%H:%M:%S"), cn, h, r["M1_ratio_group_conformal"]["all"]["coverage"], r["drift_monitor_flag_rate"], flush=True)
        del df
    out["runtime_s"] = round(time.time() - t0, 1)
    G.write_json(RESULTS / "uncertainty_results.json", out)


if __name__ == "__main__":
    main()
