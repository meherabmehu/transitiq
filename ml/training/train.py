"""Phase 2B congestion prediction: baselines, candidate models, selection on validation, test evaluation, intervals.

Run from the repository root (needs the local-only V2.1 traffic_features / traffic_targets parquet files):
    python ml/training/train.py                       # ~10-15 min on 3 cores
Outputs
    models/prediction/<MODEL_VERSION>/                served artifacts + metadata.json
    ml/evaluation/results/prediction_results.json     every number of docs/ml/prediction_model_report.md
    ml/evaluation/results/leakage_audit.json
Data: SYNTHETIC (V2.1). Chronological split from datasets/synthetic/v2_1/split_manifest.json; test used once.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "3")
import numpy as np  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402

from ml.evaluation import metrics as M  # noqa: E402
from ml.features import dataset as D  # noqa: E402

MODEL_VERSION = "pred-v2.1-2026.12.24"
SEED = 42
RESULTS = REPO / "ml" / "evaluation" / "results"
ARTIFACTS = REPO / "models" / "prediction" / MODEL_VERSION
TRAIN_SUBSAMPLE = 600_000
INTERVAL_COVERAGES = (0.8, 0.9)
RATIO_GROUPS = [("ratio_ge_0.75", 0.75, 9.0), ("ratio_0.50_0.75", 0.5, 0.75), ("ratio_0.30_0.50", 0.3, 0.5),
                ("ratio_lt_0.30", -1.0, 0.3)]


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------------------------------------------- baselines
def persistence(ds: D.Dataset) -> np.ndarray:
    """Last observed speed at or before t (speed_kph, else 5/10/15-min lags)."""
    p = ds.cols["speed_kph"].copy()
    for c in ("speed_lag_5min", "speed_lag_10min", "speed_lag_15min"):
        p = np.where(np.isnan(p), ds.cols[c], p)
    return p


def train_profiles(ds: D.Dataset, train_rows: np.ndarray) -> dict:
    """Training-period road average and road x hour x day-type means (fitted on train rows only)."""
    N = ds.n_edges
    e = ds.edge_index()
    hour = np.repeat(ds.timestamps.hour.to_numpy(), N)
    wk = ds.cols["is_weekend"].astype(int)
    s = ds.cols["speed_kph"]
    m = train_rows & ~np.isnan(s)
    road_avg = np.bincount(e[m], s[m], N) / np.maximum(np.bincount(e[m], None, N), 1)
    key = (e * 24 + hour) * 2 + wk
    tod_sum = np.bincount(key[m], s[m], N * 48)
    tod_cnt = np.bincount(key[m], None, N * 48)
    tod = np.where(tod_cnt > 0, tod_sum / np.maximum(tod_cnt, 1), np.nan)
    return {"road_average": road_avg.astype(np.float32), "time_of_day": tod.astype(np.float32)}


def baseline_predictions(ds: D.Dataset, prof: dict, horizon: int) -> dict[str, np.ndarray]:
    N, k = ds.n_edges, D.HORIZONS[horizon]
    e = ds.edge_index()
    t_hour = np.repeat((ds.timestamps + np.timedelta64(5 * k, "m")).hour.to_numpy(), N)
    t_wk = ds.shift_rows(ds.cols["is_weekend"], k)
    t_wk = np.where(np.isnan(t_wk), ds.cols["is_weekend"], t_wk).astype(int)
    return {
        "persistence": persistence(ds),
        "road_average_train": prof["road_average"][e],
        "same_slot_history_target_time": ds.feature("speed_hist_target_slot", horizon),
        "time_of_day_train_hourly": prof["time_of_day"][(e * 24 + t_hour) * 2 + t_wk],
    }


# ----------------------------------------------------------------------------------------------------- models
class RidgeModel:
    """Median imputation (train) + standardisation + ridge regression, stored as plain arrays."""

    kind = "ridge"

    def fit(self, X: np.ndarray, y: np.ndarray, alpha: float = 1.0) -> "RidgeModel":
        from sklearn.linear_model import Ridge

        self.median = np.nanmedian(X, axis=0)
        self.median = np.where(np.isnan(self.median), 0.0, self.median)
        Z = self._prep(X, fit=True)
        r = Ridge(alpha=alpha).fit(Z, y)
        self.coef, self.intercept = r.coef_.astype(np.float64), float(r.intercept_)
        return self

    def _prep(self, X: np.ndarray, fit: bool = False) -> np.ndarray:
        Z = np.where(np.isnan(X), self.median, X).astype(np.float64)
        if fit:
            self.mean, self.std = Z.mean(axis=0), Z.std(axis=0)
            self.std = np.where(self.std > 0, self.std, 1.0)
        return (Z - self.mean) / self.std

    def predict(self, X: np.ndarray) -> np.ndarray:
        return (self._prep(X) @ self.coef + self.intercept).astype(np.float32)

    def to_json(self) -> dict:
        return {k: getattr(self, k).tolist() if isinstance(getattr(self, k), np.ndarray) else getattr(self, k)
                for k in ("median", "mean", "std", "coef", "intercept")}


def fit_hgb(X, y, seed):
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(loss="absolute_error", max_iter=300, learning_rate=0.1, max_leaf_nodes=63,
                                         min_samples_leaf=100, l2_regularization=1.0, early_stopping=False,
                                         random_state=seed).fit(X, y)


def fit_xgb(X, y, seed):
    import xgboost as xgb

    return xgb.XGBRegressor(n_estimators=400, max_depth=8, learning_rate=0.08, subsample=0.8, colsample_bytree=0.8,
                            min_child_weight=20, objective="reg:absoluteerror", tree_method="hist", n_jobs=3,
                            random_state=seed).fit(X, y)


def predict_clip(model, X: np.ndarray, ffs: np.ndarray) -> np.ndarray:
    return np.clip(model.predict(X).astype(np.float32), 0.5, ffs * 1.1)   # same physical range as the observations


# ----------------------------------------------------------------------------------------------------- intervals
def ratio_group(ds: D.Dataset) -> np.ndarray:
    """Interval group per row: current observed speed-ratio band, 4 = speed missing at t."""
    r = ds.cols["speed_ratio"]
    g = np.full(len(r), 4, dtype=np.int8)
    for i, (_, lo, hi) in enumerate(RATIO_GROUPS):
        g[(r >= lo) & (r < hi)] = i
    return g


def conformal(res_val: np.ndarray, grp_val: np.ndarray, cov: float) -> dict:
    """Split-conformal absolute-residual quantile per group (finite-sample rank ceil((n+1)cov))."""
    out = {}
    for g in range(5):
        a = np.sort(np.abs(res_val[grp_val == g]))
        if len(a) < 50:
            a = np.sort(np.abs(res_val))
        rank = min(len(a) - 1, int(np.ceil((len(a) + 1) * cov)) - 1)
        out[g] = {"half_width_kph": round(float(a[rank]), 4), "n_validation": int((grp_val == g).sum())}
    return out


# ----------------------------------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--subsample", type=int, default=TRAIN_SUBSAMPLE)
    ap.add_argument("--skip-upper-bound", action="store_true")
    a = ap.parse_args()
    t_start = time.time()
    G.check_write_path(RESULTS)
    G.check_write_path(ARTIFACTS)
    RESULTS.mkdir(parents=True, exist_ok=True)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    sim_extra = [] if a.skip_upper_bound else D.simulator_only_additions()
    ds = D.load(D.CANONICAL_DIR, extra_features=sim_extra)
    log(f"loaded {ds.n_rows} rows")
    FEATS = D.model_features()
    rt_names = D.road_type_names(ds.road_ids)

    from ml.training import leakage
    audit = leakage.run(ds)
    G.write_text((RESULTS / "leakage_audit.json"), json.dumps(audit, indent=2, default=str))
    log(f"leakage audit passed={audit['all_passed']}")
    if not audit["all_passed"]:
        raise SystemExit("leakage audit failed - fix features before training")

    split = {s: ds.split_mask(s) for s in ("train", "validation", "test")}
    prof = train_profiles(ds, split["train"])
    hour = np.repeat(ds.timestamps.hour.to_numpy(), ds.n_edges)
    ctx_all = {"road_type_code": ds.cols["road_type_code"], "free_flow_speed_kph": ds.cols["free_flow_speed_kph"],
               "hour": hour, "control_type_code": ds.cols["control_type_code"], "incident_active": ds.cols["incident_active"]}
    ffs = ds.cols["free_flow_speed_kph"]
    grp = ratio_group(ds)
    results: dict = {"model_version": MODEL_VERSION, "dataset_version": "v2.1", "synthetic": True, "seed": SEED,
                     "features": FEATS, "train_subsample_rows_tree_models": a.subsample, "horizons": {}}
    served: dict = {}
    preds_store: dict = {}

    for h, k in D.HORIZONS.items():
        y = ds.cols[D.TARGET_COL[h]]
        base = baseline_predictions(ds, prof, h)
        common = ~np.isnan(y)
        for v in base.values():
            common &= ~np.isnan(v)
        tr = split["train"] & ~np.isnan(y)
        tr_idx = np.where(tr)[0]
        sub = np.sort(rng.choice(tr_idx, size=min(a.subsample, len(tr_idx)), replace=False))
        log(f"h={h}: train rows {len(tr_idx)}, subsample {len(sub)}")
        Xtr_full = ds.matrix(h, tr_idx, FEATS)
        Xsub = ds.matrix(h, sub, FEATS)
        models = {}
        t0 = time.time()
        models["ridge"] = RidgeModel().fit(Xtr_full, y[tr_idx])
        del Xtr_full
        models["hist_gradient_boosting"] = fit_hgb(Xsub, y[sub], SEED)
        models["xgboost"] = fit_xgb(Xsub, y[sub], SEED)
        fit_s = round(time.time() - t0, 1)
        log(f"h={h}: fitted models in {fit_s}s")
        if h == 15 and sim_extra:
            Xu = ds.matrix(h, sub, FEATS + sim_extra)
            upper = fit_xgb(Xu, y[sub], SEED)
            del Xu
        hres: dict = {"target": D.TARGET_COL[h], "fit_seconds_all_models": fit_s, "validation": {}, "test": {}}
        pred_full: dict[str, dict[str, np.ndarray]] = {}
        for s in ("validation", "test"):
            rows = split[s] & ~np.isnan(y)
            X = ds.matrix(h, rows, FEATS)
            P = {n: predict_clip(m, X, ffs[rows]) for n, m in models.items()}
            if h == 15 and sim_extra:
                P["UPPER_BOUND_xgboost_simulator_features_NOT_SERVED"] = predict_clip(upper, ds.matrix(h, rows, FEATS + sim_extra), ffs[rows])
            for n, v in base.items():
                P[n] = v[rows]
            pred_full[s] = {"rows": rows, **P}
            cm = common[rows]
            n_rows, n_common = int(rows.sum()), int(cm.sum())
            ctx = {c: v[rows][cm] for c, v in ctx_all.items()}
            if s == "validation":
                hres[s] = {"evaluated_rows_common": n_common, "rows_with_target": n_rows,
                           "mae_common_rows": {n: M.reg(p[cm] - y[rows][cm])["mae"] for n, p in P.items()}}
            else:
                hres[s] = {"evaluated_rows_common": n_common, "rows_with_target": n_rows,
                           "common_rows_definition": "test rows (connectors excluded) with a target and all four baselines defined",
                           "metrics_common_rows": {n: M.breakdown(p[cm], y[rows][cm], ctx, rt_names) for n, p in P.items()},
                           "models_all_target_rows": {n: M.reg(P[n] - y[rows]) for n in models}}
        # selection on validation MAE (common rows), candidate models and baselines alike
        val = hres["validation"]["mae_common_rows"]
        cands = {n: v for n, v in val.items() if not n.startswith("UPPER")}
        best = min(cands, key=cands.get)
        hres["selected_by_validation_mae"] = best
        log(f"h={h}: validation MAE {json.dumps(val)} -> {best}")
        # conformal intervals for the selected predictor
        vrows = pred_full["validation"]["rows"]
        res_v = pred_full["validation"][best] - y[vrows]
        okv = ~np.isnan(res_v)
        trows = pred_full["test"]["rows"]
        pt = pred_full["test"][best]
        ints = {}
        for cov in INTERVAL_COVERAGES:
            q = conformal(res_v[okv], grp[vrows][okv], cov)
            hw = np.array([q[g]["half_width_kph"] for g in range(5)])[grp[trows]]
            okt = ~np.isnan(pt)
            lo, hi = np.maximum(pt - hw, 0), pt + hw
            inside = (y[trows] >= lo) & (y[trows] <= hi)
            by = {}
            for g, (gn, _, _) in enumerate(RATIO_GROUPS + [("speed_missing_at_t", 0, 0)]):
                mg = okt & (grp[trows] == g)
                by[gn] = {"half_width_kph": q[g]["half_width_kph"], "n_validation": q[g]["n_validation"],
                          "test_coverage": round(float(inside[mg].mean()), 4) if mg.any() else None, "n_test": int(mg.sum())}
            ints[f"{int(cov * 100)}pct"] = {"nominal": cov, "test_coverage_overall": round(float(inside[okt].mean()), 4),
                                            "mean_width_kph": round(float((hi - lo)[okt].mean()), 4), "n_test": int(okt.sum()),
                                            "by_current_ratio_group": by}
        hres["intervals_selected_model"] = {"method": "split conformal on validation absolute residuals, per current speed-ratio "
                                            "group (5 groups); lower bound clipped at 0", **ints}
        results["horizons"][f"{h}min"] = hres
        preds_store[h] = {"test_rows": trows, "pred": pt, "best": best,
                          "val_rows": vrows, "val_pred": pred_full["validation"][best],
                          "model_test": {n: pred_full["test"][n] for n in models},
                          "model_val": {n: pred_full["validation"][n] for n in models}}
        served[h] = {"name": best, "model": models.get(best), "intervals": {c: conformal(res_v[okv], grp[vrows][okv], c)
                                                                            for c in INTERVAL_COVERAGES}}
        del pred_full

    results["classification_15min"] = classify(ds, split, preds_store, FEATS, rng, a.subsample)
    results["runtime_s"] = round(time.time() - t_start, 1)
    save_artifacts(ds, served, results, FEATS)
    G.write_text((RESULTS / "prediction_results.json"), json.dumps(results, indent=2, default=str))
    log(f"done in {results['runtime_s']} s")


def classify(ds, split, preds_store, FEATS, rng, subsample) -> dict:
    """Congestion within 15 min (datasets/derived congestion_within_15min, true-state hysteresis events)."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    lab = ds.cols.get("evt_congestion_within_15min")
    if lab is None:
        return {"skipped": "derived congestion_event_targets.parquet missing"}
    ffs = ds.cols["free_flow_speed_kph"]
    tr = np.where(split["train"] & ~np.isnan(lab))[0]
    sub = np.sort(rng.choice(tr, size=min(subsample, len(tr)), replace=False))
    clf = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.1, max_leaf_nodes=63, min_samples_leaf=100,
                                         early_stopping=False, random_state=SEED).fit(ds.matrix(15, sub, FEATS), lab[sub])
    scores = {}
    for s in ("validation", "test"):
        rows = split[s] & ~np.isnan(lab)
        sc = {"hgb_classifier_score": clf.predict_proba(ds.matrix(15, rows, FEATS))[:, 1].astype(np.float32),
              "persistence_ratio": 1 - persistence(ds)[rows] / ffs[rows],
              "same_slot_target_time_ratio": 1 - ds.feature("speed_hist_target_slot", 15)[rows] / ffs[rows]}
        # regression of the selected 15-min speed model (rows with a speed target only)
        st = preds_store[15]
        key = "test_rows" if s == "test" else "val_rows"
        full = np.full(ds.n_rows, np.nan, np.float32)
        full[st[key]] = st["pred"] if s == "test" else st["val_pred"]
        sc["selected_regression_15min_ratio"] = 1 - full[rows] / ffs[rows]
        scores[s] = (rows, sc)
    out = {"label": "congestion_within_15min (datasets/derived/congestion_event_targets.parquet): a true-state congestion "
                    "event (2 intervals at speed ratio < 0.30 to enter, hysteresis exit) is active at some interval in "
                    "(t, t+15 min]", "scores_are_not_calibrated_probabilities": True,
           "threshold_selection": "maximum F1 on validation, applied unchanged to test", "test": {}}
    vrows, vsc = scores["validation"]
    trows, tsc = scores["test"]
    state = np.full(ds.n_rows, np.nan, np.float32)        # true event state at t = congestion_within_5min at t-1
    state[ds.n_edges:] = ds.cols["evt_congestion_within_5min"][:-ds.n_edges]
    t_iv = np.where(trows)[0] // ds.n_edges
    for n in vsc:
        thr = M.best_f1_threshold(vsc[n], lab[vrows])
        res = M.classification(tsc[n], lab[trows], thr)
        alarm = np.full(ds.n_rows, np.nan, np.float32)
        alarm[trows] = (tsc[n] >= thr).astype(np.float32)
        res["lead_time"] = M.event_lead_times(alarm, state, ds.n_edges, (t_iv.min(), t_iv.max() + 1))
        out["test"][n] = res
    out["positive_rate_test"] = round(float(lab[trows].mean()), 4)
    # four-level V1 congestion class at +15 min from the selected regression vs persistence
    y4 = ds.cols["target_congestion_15min"]
    st = preds_store[15]
    rows = st["test_rows"]
    ok = ~np.isnan(y4[rows]) & ~np.isnan(st["pred"]) & ~np.isnan(persistence(ds)[rows])
    from sklearn.metrics import accuracy_score, f1_score
    four = {}
    for n, sp in (("selected_regression", st["pred"]), ("persistence", persistence(ds)[rows]),
                  ("same_slot_history_target_time", ds.feature("speed_hist_target_slot", 15)[rows])):
        m = ok & ~np.isnan(sp)
        r = sp[m] / ffs[rows][m]
        yp = np.where(r >= 0.75, 0, np.where(r >= 0.5, 1, np.where(r >= 0.3, 2, 3)))
        four[n] = {"accuracy": round(float(accuracy_score(y4[rows][m], yp)), 4),
                   "macro_f1": round(float(f1_score(y4[rows][m], yp, average="macro")), 4), "n": int(m.sum())}
    out["four_level_target_congestion_15min_test"] = four
    import joblib
    joblib.dump(clf, ARTIFACTS / "classifier_congestion_within_15min.joblib", compress=3)
    out["classifier_threshold_validation_f1"] = round(M.best_f1_threshold(vsc["hgb_classifier_score"], lab[vrows]), 4)
    return out


def save_artifacts(ds, served, results, FEATS) -> None:
    import joblib

    meta = {"model_version": MODEL_VERSION, "created_by": "ml/training/train.py", "seed": SEED,
            "dataset_version": "v2.1", "synthetic": True,
            "dataset_files_sha256": {n: sha256(ds.data_dir / f"{n}.parquet") for n in ("traffic_features", "traffic_targets")},
            "dataset_manifest_sha256": sha256(ds.data_dir / "dataset_manifest.json"),
            "operational_manifest_sha256": sha256(D.OPERATIONAL_MANIFEST),
            "feature_order": FEATS, "derived_features": {
                "speed_hist_target_slot": "speed_hist_same_slot read from the feature row of the target interval t+h "
                                          "(strictly earlier days only; known at t)",
                "speed_hist_target_minus_current": "speed_hist_target_slot - speed_hist_same_slot"},
            "simulator_only_columns_excluded": sorted(D.SIMULATOR_ONLY), "row_filter": "is_junction_connector == False",
            "output_range_kph": "clipped to [0.5, 1.1 x free_flow_speed_kph]",
            "interval_groups": [g[0] for g in RATIO_GROUPS] + ["speed_missing_at_t"],
            "training_config": {"split": "train days 1-21, validation 22-25, test 26-30 (split_manifest.json, 30-min gaps)",
                                "tree_subsample_rows": results["train_subsample_rows_tree_models"],
                                "ridge": "all training rows, alpha 1, median imputation + standardisation",
                                "hist_gradient_boosting": "loss=absolute_error, 300 iter, lr 0.1, 63 leaves, min leaf 100",
                                "xgboost": "reg:absoluteerror, 400 trees, depth 8, lr 0.08, subsample 0.8, colsample 0.8"},
            "horizons": {}}
    for h, s in served.items():
        hm = {"selected": s["name"], "intervals": {f"{int(c * 100)}pct": {str(g): v["half_width_kph"] for g, v in q.items()}
                                                    for c, q in s["intervals"].items()},
              "validation_mae_common_rows": results["horizons"][f"{h}min"]["validation"]["mae_common_rows"][s["name"]],
              "test_metrics_common_rows": results["horizons"][f"{h}min"]["test"]["metrics_common_rows"][s["name"]]["all"]}
        m = s["model"]
        if m is None:
            hm["model_type"] = "baseline"
        elif isinstance(m, RidgeModel):
            hm["model_type"], hm["file"] = "ridge_json", f"ridge_{h}min.json"
            G.write_text((ARTIFACTS / hm["file"]), json.dumps(m.to_json()))
        elif m.__class__.__name__ == "XGBRegressor":
            hm["model_type"], hm["file"] = "xgboost_ubj", f"xgboost_{h}min.ubj"
            m.get_booster().save_model(str(ARTIFACTS / hm["file"]))
        else:
            hm["model_type"], hm["file"] = "sklearn_joblib", f"hgb_{h}min.joblib"
            joblib.dump(m, ARTIFACTS / hm["file"], compress=3)
        if "file" in hm:
            hm["file_sha256"] = sha256(ARTIFACTS / hm["file"])
        meta["horizons"][str(h)] = hm
    clf = ARTIFACTS / "classifier_congestion_within_15min.joblib"
    if clf.exists():
        meta["classifier_15min"] = {"file": clf.name, "file_sha256": sha256(clf), "label": "congestion_within_15min",
                                    "score_note": "uncalibrated score, not a probability",
                                    "threshold": results["classification_15min"].get("classifier_threshold_validation_f1")}
    import sklearn
    import xgboost
    meta["library_versions"] = {"numpy": np.__version__, "scikit_learn": sklearn.__version__, "xgboost": xgboost.__version__}
    meta["artifact_bytes"] = {p.name: p.stat().st_size for p in ARTIFACTS.iterdir() if p.is_file() and p.name != "metadata.json"}
    G.write_text((ARTIFACTS / "metadata.json"), json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
