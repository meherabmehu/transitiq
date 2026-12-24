"""Regression / classification metrics with sample counts (no MAPE)."""

from __future__ import annotations

import numpy as np

TOD_BANDS = [("night_00_06", 0, 6), ("early_06_08", 6, 8), ("am_peak_08_11", 8, 11), ("midday_11_16", 11, 16),
             ("pm_peak_16_20", 16, 20), ("evening_20_24", 20, 24)]
LEVEL_BANDS = [("free_ge_0.75", 0.75, 9.0), ("light_0.50_0.75", 0.50, 0.75), ("moderate_0.30_0.50", 0.30, 0.50),
               ("heavy_lt_0.30", -1.0, 0.30)]


def reg(err: np.ndarray) -> dict | None:
    err = err[~np.isnan(err)]
    if len(err) == 0:
        return None
    a = np.abs(err)
    return {"mae": round(float(a.mean()), 4), "rmse": round(float(np.sqrt((err.astype(np.float64) ** 2).mean())), 4),
            "median_ae": round(float(np.median(a)), 4), "bias": round(float(err.mean()), 4), "n": int(len(err))}


def breakdown(pred: np.ndarray, y: np.ndarray, ctx: dict[str, np.ndarray], road_type_names: dict[int, str]) -> dict:
    """Metrics overall and by road category, target congestion level, time of day, signal control, incident."""
    e = pred - y
    out = {"all": reg(e)}
    rt = ctx["road_type_code"]
    out["by_road_type"] = {road_type_names.get(int(k), str(int(k))): reg(e[rt == k]) for k in np.unique(rt)}
    ratio = y / ctx["free_flow_speed_kph"]
    out["by_target_congestion_level"] = {n: reg(e[(ratio >= lo) & (ratio < hi)]) for n, lo, hi in LEVEL_BANDS}
    out["congested_subset_target_ratio_lt_0.5"] = reg(e[ratio < 0.5])
    hr = ctx["hour"]
    out["by_time_of_day"] = {n: reg(e[(hr >= lo) & (hr < hi)]) for n, lo, hi in TOD_BANDS}
    sig = np.isin(ctx["control_type_code"], (3, 4))
    out["signal_controlled"] = {"signalized_or_potentially_signalized": reg(e[sig]), "not_signal_controlled": reg(e[~sig])}
    inc = ctx["incident_active"] > 0
    out["incident"] = {"incident_active": reg(e[inc]), "normal": reg(e[~inc])}
    return out


def classification(score: np.ndarray, y: np.ndarray, threshold: float) -> dict:
    """Binary metrics at a fixed threshold plus threshold-free PR-AUC (average precision)."""
    from sklearn.metrics import average_precision_score

    ok = ~np.isnan(score) & ~np.isnan(y)
    s, t = score[ok], y[ok].astype(bool)
    p = s >= threshold
    tp, fp = int((p & t).sum()), int((p & ~t).sum())
    fn, tn = int((~p & t).sum()), int((~p & ~t).sum())
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else 0.0
    return {"threshold": round(float(threshold), 4), "n": int(ok.sum()), "positives": int(t.sum()),
            "precision": None if prec is None else round(prec, 4), "recall": None if rec is None else round(rec, 4),
            "f1": round(f1, 4), "pr_auc_average_precision": round(float(average_precision_score(t, s)), 4) if t.any() else None,
            "confusion_matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
            "false_alarm_rate_fp_over_negatives": round(fp / (fp + tn), 5) if fp + tn else None,
            "missed_event_rate_fn_over_positives": round(fn / (tp + fn), 4) if tp + fn else None}


def best_f1_threshold(score: np.ndarray, y: np.ndarray) -> float:
    from sklearn.metrics import precision_recall_curve

    ok = ~np.isnan(score) & ~np.isnan(y)
    p, r, thr = precision_recall_curve(y[ok].astype(bool), score[ok])
    f1 = np.where(p[:-1] + r[:-1] > 0, 2 * p[:-1] * r[:-1] / np.maximum(p[:-1] + r[:-1], 1e-12), 0)
    return float(thr[int(np.argmax(f1))])


def event_lead_times(alarm: np.ndarray, state: np.ndarray, n_edges: int, rows_interval: np.ndarray,
                     max_lead_intervals: int = 6) -> dict:
    """Lead time of alarms before event onsets.

    ``alarm`` / ``state``: full-layout [T*N] arrays (NaN = not evaluated). An onset is an interval where the true event
    state switches 0 -> 1. Lead = intervals between the first alarm in the contiguous alarm run ending at or after the
    onset: the earliest alarm in [onset - max_lead_intervals, onset] (0 = alarm raised only at the onset; no alarm in the
    window = missed).
    ``rows_interval`` restricts onsets to the evaluated interval range [lo, hi).
    """
    T = len(alarm) // n_edges
    A = np.nan_to_num(alarm.reshape(T, n_edges), nan=0).astype(bool)
    S = state.reshape(T, n_edges)
    lo, hi = int(rows_interval[0]), int(rows_interval[1])
    leads, missed = [], 0
    for e in range(n_edges):
        s = S[:, e]
        if np.isnan(s[lo:hi]).all():
            continue
        s0 = np.nan_to_num(s, nan=0).astype(bool)
        on = np.where(s0[1:] & ~s0[:-1])[0] + 1
        on = on[(on >= lo) & (on < hi)]
        for t in on:
            w = np.where(A[t - max_lead_intervals:t + 1, e])[0]
            if not len(w):
                missed += 1
                continue
            leads.append(max_lead_intervals - int(w[0]))
    leads = np.array(leads)
    n = len(leads) + missed
    return {"onsets": int(n), "detected_by_onset": int(len(leads)), "missed": int(missed),
            "detection_rate": round(len(leads) / n, 4) if n else None,
            "lead_minutes_median": float(np.median(leads) * 5) if len(leads) else None,
            "lead_minutes_mean": round(float(leads.mean() * 5), 2) if len(leads) else None,
            "share_with_lead_ge_5min": round(float((leads >= 1).mean()), 4) if len(leads) else None,
            "share_with_lead_ge_15min": round(float((leads >= 3).mean()), 4) if len(leads) else None,
            "note": f"alarm must be active at some interval in [onset-{max_lead_intervals}, onset]; lead = onset minus "
                    "the earliest alarm in that window (5-min resolution)"}
