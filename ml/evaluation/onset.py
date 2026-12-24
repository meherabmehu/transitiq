"""Congestion ONSET classification (15 min), separated from event persistence; calibration and event-level metrics.

    python ml/evaluation/onset.py   ->  ml/evaluation/results/onset_results.json, models/prediction/onset-*/ (candidate)

Label: congestion_within_15min (true-state hysteresis events; canonical: datasets/derived, jitter:
datasets/synthetic/v2_1_exp_signal_jitter/congestion_event_targets.parquet). Rows are split by the TRUE event state
at t (evaluation stratification; labels only): state 1 = persistence part (the event simply continues), state 0 =
onset part (is a new event starting within 15 min?). Models are trained on state-0 rows of the canonical training
sample, selected on canonical validation (PR-AUC), thresholds = max F1 on validation, calibrators (isotonic, Platt)
fitted on validation. Test days (canonical and jitter) are used once for the reported numbers. SYNTHETIC data.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402
from ml.evaluation import metrics as M  # noqa: E402
from ml.evaluation.ablation import BASE, CACHE, RESULTS, SEED, load  # noqa: E402
from ml.features import sample as S  # noqa: E402

LABEL, STATE = "evt_congestion_within_15min", "evt_state_now"
WINDOW = 6   # lead-time window, intervals before the onset


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def fit_clf(df, feats, weight: bool):
    import xgboost as xgb

    y = df[LABEL].to_numpy()
    spw = float((y == 0).sum() / max((y == 1).sum(), 1)) if weight else 1.0
    return xgb.XGBClassifier(n_estimators=300, max_depth=6, learning_rate=0.08, subsample=0.8, colsample_bytree=0.8,
                             min_child_weight=20, tree_method="hist", n_jobs=2, random_state=SEED,
                             scale_pos_weight=spw).fit(df[S.columns_for(feats, 15)].to_numpy(np.float32), y)


def onset_rows(df):
    return df[(df[STATE] == 0) & df[LABEL].notna()]


def ece(p, y, bins=10):
    e, curve = 0.0, []
    edges = np.linspace(0, 1, bins + 1)
    for i in range(bins):
        m = (p >= edges[i]) & ((p < edges[i + 1]) if i < bins - 1 else (p <= 1))
        if m.any():
            e += m.mean() * abs(p[m].mean() - y[m].mean())
            curve.append({"bin": f"{edges[i]:.1f}-{edges[i + 1]:.1f}", "n": int(m.sum()), "mean_score": round(float(p[m].mean()), 4),
                          "observed_rate": round(float(y[m].mean()), 4)})
    return round(float(e), 4), curve


def calib_report(p, y):
    e, curve = ece(p, y)
    return {"brier": round(float(np.mean((p - y) ** 2)), 5), "ece_10bins": e, "reliability_curve": curve}


def degrade_sample(df, mode, rng):
    d = df.copy()
    if mode == "missing":
        hit = rng.random(len(d)) < 0.2
        for c in ("speed_kph", "speed_ratio", "flow_vph", "speed_lag_5min", "flow_lag_5min", "speed_trend_15min", "speed_lag5_minus_lag10"):
            d.loc[hit, c] = np.nan
        d.loc[hit, "is_observation_missing"] = 1.0
        d.loc[hit, "observation_age_intervals"] = np.maximum(d.loc[hit, "observation_age_intervals"], 1)
    elif mode == "delayed":   # approximation in sample form: current <- 10-min-old values, older lags unknown
        roads = rng.random(int(d["edge"].max()) + 1) < 0.3
        hit = roads[d["edge"].to_numpy()]
        d.loc[hit, "speed_kph"] = d.loc[hit, "speed_lag_10min"]
        d.loc[hit, "speed_ratio"] = d.loc[hit, "speed_lag_10min"] / d.loc[hit, "free_flow_speed_kph"]
        d.loc[hit, "speed_lag_5min"] = d.loc[hit, "speed_lag_15min"]
        for c in ("speed_lag_10min", "speed_lag_15min", "flow_vph", "flow_lag_5min", "speed_trend_15min", "speed_lag5_minus_lag10"):
            d.loc[hit, c] = np.nan
        d.loc[hit, "is_observation_missing"] = 1.0
        d.loc[hit, "observation_age_intervals"] = d.loc[hit, "observation_age_intervals"] + 2
    return d


def event_level(df, alarm_on_state0: np.ndarray, n_edges: int = 517) -> dict:
    """Onsets (true state 0 -> 1) detected by an alarm in [onset - WINDOW, onset - 1]; false-alarm episodes."""
    iv = df["interval"].to_numpy()
    e = df["edge"].to_numpy()
    t0, T = iv.min(), iv.max() - iv.min() + 1
    st = np.zeros((T, n_edges), bool)
    al = np.zeros((T, n_edges), bool)
    seen = np.zeros((T, n_edges), bool)
    st[iv - t0, e] = df[STATE].to_numpy() == 1
    seen[iv - t0, e] = True
    al[iv - t0, e] = alarm_on_state0
    roads = np.unique(e)
    leads, missed, false_eps, eps, road_days_rep = [], 0, 0, 0, 0
    days = T / 288
    for r in roads:
        s, a = st[:, r], al[:, r]
        for t in np.where(s[1:] & ~s[:-1])[0] + 1:
            if t < WINDOW:
                continue
            w = np.where(a[t - WINDOW:t])[0]
            (leads.append(WINDOW - int(w[0])) if len(w) else None)
            missed += 0 if len(w) else 1
        d = np.diff(np.r_[0, a.astype(int), 0])
        fe_by_day: dict[int, int] = {}
        for s0, e0 in zip(np.where(d == 1)[0], np.where(d == -1)[0]):
            eps += 1
            if not s[s0:min(T, e0 + 3)].any():
                false_eps += 1
                fe_by_day[s0 // 288] = fe_by_day.get(s0 // 288, 0) + 1
        road_days_rep += sum(1 for v in fe_by_day.values() if v >= 2)
    leads = np.array(leads)
    n = len(leads) + missed
    rd = len(roads) * days
    return {"onsets": int(n), "detected_before_onset": int(len(leads)), "missed_onsets": int(missed),
            "onset_detection_rate": round(len(leads) / n, 4) if n else None,
            "lead_minutes_median": float(np.median(leads) * 5) if len(leads) else None,
            "lead_minutes_mean": round(float(leads.mean() * 5), 2) if len(leads) else None,
            "alarm_episodes": int(eps), "false_alarm_episodes": int(false_eps),
            "false_alarm_episodes_per_road_day": round(false_eps / rd, 4),
            "road_days_with_repeated_false_alarms_ge2": int(road_days_rep),
            "share_road_days_with_repeated_false_alarms": round(road_days_rep / rd, 4),
            "definition": f"alarm = score >= threshold on a not-yet-congested row; detected = alarm at some interval in "
                          f"[onset - {WINDOW * 5} min, onset - 5 min]; false episode = alarm run with no event within 15 min of its end"}


def main() -> None:
    from sklearn.isotonic import IsotonicRegression
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score

    t0 = time.time()
    rng = np.random.default_rng(SEED)
    tr, val = load("canonical_train"), load("canonical_val")
    tro, vao = onset_rows(tr), onset_rows(val)
    out = {"synthetic": True, "label": LABEL, "seed": SEED, "train_rows_onset": int(len(tro)), "val_rows_onset": int(len(vao)),
           "train_positive_rate_onset": round(float(tro[LABEL].mean()), 4),
           "persistence_part": {}, "candidates": {}, "scores_are_probabilities": "only the calibrated variants, and only "
           "as measured on the synthetic test days below"}
    for name, df in (("canonical_val", val),):
        inev = df[(df[STATE] == 1) & df[LABEL].notna()]
        out["persistence_part"][name] = {"rows_in_event": int(len(inev)), "share_label_positive": round(float(inev[LABEL].mean()), 4),
                                         "note": "'event continues' is right for this share of in-event rows"}
    cands = {"base_unweighted": (BASE, False), "base_weighted": (BASE, True),
             "base_plus_new_unweighted": (BASE + S.NEW_FEATURES, False), "base_plus_new_weighted": (BASE + S.NEW_FEATURES, True)}
    models = {}
    for n, (fs, w) in cands.items():
        m = fit_clf(tro, fs, w)
        s = m.predict_proba(vao[S.columns_for(fs, 15)].to_numpy(np.float32))[:, 1]
        thr = M.best_f1_threshold(s, vao[LABEL].to_numpy())
        out["candidates"][n] = {"n_features": len(fs), "class_weighting": w,
                                "val_pr_auc": round(float(average_precision_score(vao[LABEL], s)), 4),
                                "val_at_threshold": M.classification(s.astype(np.float32), vao[LABEL].to_numpy(np.float32), thr)}
        models[n] = (m, fs)
        log(f"{n}: val PR-AUC {out['candidates'][n]['val_pr_auc']}")
    best = max(out["candidates"], key=lambda k: out["candidates"][k]["val_pr_auc"])
    out["selected_by_validation_pr_auc"] = best
    m, fs = models[best]
    sv = m.predict_proba(vao[S.columns_for(fs, 15)].to_numpy(np.float32))[:, 1]
    yv = vao[LABEL].to_numpy()
    iso = IsotonicRegression(out_of_bounds="clip").fit(sv, yv)
    lg = lambda p: np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))  # noqa: E731
    platt = LogisticRegression().fit(lg(sv)[:, None], yv)
    cal = {"raw": lambda p: p, "isotonic": iso.predict, "platt": lambda p: platt.predict_proba(lg(p)[:, None])[:, 1]}
    thr = {k: M.best_f1_threshold(f(sv).astype(np.float32), yv.astype(np.float32)) for k, f in cal.items()}
    out["thresholds_validation_f1"] = {k: round(v, 4) for k, v in thr.items()}
    out["calibration_validation"] = {k: calib_report(f(sv), yv) for k, f in cal.items()}
    # baselines (same rows, thresholds on validation)
    def bscores(df):
        ffs = df["free_flow_speed_kph"].to_numpy()
        p = df["speed_kph"].to_numpy()
        for c in ("speed_lag_5min", "speed_lag_10min", "speed_lag_15min"):
            p = np.where(np.isnan(p), df[c].to_numpy(), p)
        return {"persistence_ratio": 1 - p / ffs, "same_slot_target_time_ratio": 1 - df["speed_hist_target_slot_15"].to_numpy() / ffs}
    bthr = {k: M.best_f1_threshold(v.astype(np.float32), yv.astype(np.float32)) for k, v in bscores(vao).items()}
    del tr
    # ---------------- test (once) ----------------
    G.check_write_path(CACHE)
    test_sets = {"canonical": load("canonical_test")}
    jt = CACHE / "jitter_test.parquet"
    if jt.exists():
        test_sets["jitter"] = load("jitter_test")
    out["test"] = {}
    for tn, full in test_sets.items():
        if LABEL not in full or full[LABEL].isna().all():
            out["test"][tn] = "no event labels"
            continue
        conds = {"all": full, "missing_20pct": degrade_sample(full, "missing", rng), "delayed_10min_30pct_roads": degrade_sample(full, "delayed", rng)}
        res_t = {}
        for cn, df in conds.items():
            o = onset_rows(df)
            y = o[LABEL].to_numpy().astype(np.float32)
            raw = m.predict_proba(o[S.columns_for(fs, 15)].to_numpy(np.float32))[:, 1]
            sub = {"normal_offpeak_no_incident": ((o["is_peak_hour"] == 0) & (o["incident_active"] == 0) & (o["neighbour_incident"] == 0)).to_numpy(),
                   "peak": (o["is_peak_hour"] == 1).to_numpy(),
                   "incident_on_road_or_neighbour": ((o["incident_active"] > 0) | (o["neighbour_incident"] > 0)).to_numpy()}
            r = {"rows_onset": int(len(o)), "positives": int(y.sum())}
            for k, f in cal.items():
                p = f(raw).astype(np.float32)
                r[k] = {"metrics": M.classification(p, y, thr[k]), "calibration": calib_report(p.astype(float), y.astype(float))}
            if cn == "all":
                for sn, mk in sub.items():
                    r[f"subset:{sn}"] = M.classification(cal["isotonic"](raw)[mk].astype(np.float32), y[mk], thr["isotonic"]) if mk.any() else None
                bs = bscores(o)
                r["baselines"] = {k: M.classification(v.astype(np.float32), y, bthr[k]) for k, v in bs.items()}
                alarm = np.zeros(len(df), bool)
                alarm[np.flatnonzero(((df[STATE] == 0) & df[LABEL].notna()).to_numpy())] = cal["isotonic"](raw) >= thr["isotonic"]
                r["event_level_selected"] = event_level(df, alarm)
                for k, v in bs.items():
                    al = np.zeros(len(df), bool)
                    al[np.flatnonzero(((df[STATE] == 0) & df[LABEL].notna()).to_numpy())] = v >= bthr[k]
                    r[f"event_level_baseline:{k}"] = event_level(df, al)
                inev = df[(df[STATE] == 1) & df[LABEL].notna()]
                r["persistence_part_rows_in_event"] = int(len(inev))
                r["persistence_part_share_continuing"] = round(float(inev[LABEL].mean()), 4)
            res_t[cn] = r
            log(f"test {tn}/{cn}: F1 {r['isotonic']['metrics']['f1']}")
        out["test"][tn] = res_t
    out["runtime_s"] = round(time.time() - t0, 1)
    G.write_json(RESULTS / "onset_results.json", out)
    import joblib

    d = G.check_write_path(REPO / "models" / "prediction" / "onset-candidate-2026.12.25")
    d.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": m, "features": fs, "isotonic": iso, "threshold_isotonic": thr["isotonic"]}, d / "onset_classifier.joblib", compress=3)
    G.write_json(d / "metadata.json", {"status": "candidate, not wired into the served prediction artifact",
                                       "label": LABEL, "feature_order": S.columns_for(fs, 15), "selected": best,
                                       "threshold_isotonic": thr["isotonic"], "results": "ml/evaluation/results/onset_results.json",
                                       "needs_features": "ml/features/sample.py extended features (offline); online computation not implemented"})


if __name__ == "__main__":
    main()
