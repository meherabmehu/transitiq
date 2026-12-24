"""Alert quality on the V2.1 test days (26-30) against datasets/derived/congestion_event_targets.parquet.

Runs the backend alert service (app.services.alerts) interval by interval with the served prediction service,
then compares alerts with the TRUE-state congestion events (simulator ground truth, evaluation only).
    python ml/evaluation/alerts_eval.py
Output: ml/evaluation/results/alert_results.json. Data are SYNTHETIC.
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

OUT = REPO / "ml" / "evaluation" / "results" / "alert_results.json"
IPD = 288
LEAD_WINDOW = 6


def episodes(a: np.ndarray) -> list[tuple[int, int]]:
    d = np.diff(np.r_[0, a.astype(int), 0])
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def score(alert: np.ndarray, state: np.ndarray, within15: np.ndarray, valid: np.ndarray, n_days: float) -> dict:
    """alert/state/within15: [T, R] bool over evaluated roads; valid: [T, R] label available."""
    label = (state | within15) & valid
    a = alert & valid
    tp, fp, fn = int((a & label).sum()), int((a & ~label).sum()), int((~a & label & valid).sum())
    leads, missed, false_eps, n_eps, switches = [], 0, 0, 0, 0
    T, R = alert.shape
    for r in range(R):
        s = state[:, r]
        on = np.where(s[1:] & ~s[:-1])[0] + 1
        for t in on:
            if t < LEAD_WINDOW:
                continue
            w = np.where(alert[t - LEAD_WINDOW:t + 1, r])[0]
            if len(w):
                leads.append(LEAD_WINDOW - int(w[0]))
            else:
                missed += 1
        for s0, e0 in episodes(alert[:, r]):
            n_eps += 1
            if not s[s0:min(T, e0 + 3)].any():
                false_eps += 1
        switches += int(np.abs(np.diff(alert[:, r].astype(int))).sum())
    leads = np.array(leads)
    rd = R * n_days
    return {"interval_level": {"tp": tp, "fp": fp, "fn": fn, "precision": round(tp / (tp + fp), 4) if tp + fp else None,
                               "recall": round(tp / (tp + fn), 4) if tp + fn else None},
            "onsets": int(len(leads) + missed), "onsets_alerted_by_onset": int(len(leads)),
            "onset_recall": round(len(leads) / (len(leads) + missed), 4) if len(leads) + missed else None,
            "lead_minutes_median": float(np.median(leads) * 5) if len(leads) else None,
            "lead_minutes_mean": round(float(leads.mean() * 5), 2) if len(leads) else None,
            "share_onsets_with_lead_ge_5min": round(float((leads >= 1).mean()), 4) if len(leads) else None,
            "alert_episodes": n_eps, "false_alert_episodes": false_eps,
            "false_alerts_per_road_day": round(false_eps / rd, 4), "alert_switches_per_road_day": round(switches / rd, 4),
            "road_days": rd}


def main() -> None:
    from app.data.context import DatasetContext
    from app.services.alerts import build_alert_service
    from app.services.prediction import build_prediction_service

    t0 = time.time()
    ctx = DatasetContext(REPO, REPO / "datasets" / "dataset_registry.json")
    pred = build_prediction_service(ctx)
    split = json.loads((ctx.synthetic_dir / "split_manifest.json").read_text(encoding="utf-8"))
    start = ctx.interval_of(pd.Timestamp(split["test"]["start"]))
    end = ctx.n_intervals
    roads = np.where(~ctx.edges["is_junction_connector"].to_numpy(bool))[0]
    tg = pd.read_parquet(REPO / "datasets" / "derived" / "congestion_event_targets.parquet",
                         columns=["timestamp", "road_id", "congestion_within_5min", "congestion_within_15min"])
    tg = tg[tg["timestamp"] >= pd.Timestamp(split["test"]["start"]) - pd.Timedelta(minutes=5)]
    iv = ((tg["timestamp"] - ctx.start) // pd.Timedelta(minutes=5)).to_numpy() - start + 1   # +1: state(t) = within5(t-1)
    ei = tg["road_id"].map(ctx.sim_index).to_numpy()
    n_t = end - start
    state = np.zeros((n_t + 1, ctx.n_edges), bool)
    w15 = np.zeros((n_t + 1, ctx.n_edges), bool)
    valid = np.zeros((n_t + 1, ctx.n_edges), bool)
    s5 = tg["congestion_within_5min"].to_numpy(dtype=float, na_value=np.nan)
    s15 = tg["congestion_within_15min"].to_numpy(dtype=float, na_value=np.nan)
    ok = (iv >= 0) & (iv <= n_t)
    state[iv[ok], ei[ok]] = s5[ok] == 1                       # event state at interval t (from within_5min at t-1)
    ok2 = (iv - 1 >= 0) & (iv - 1 < n_t)
    w15[iv[ok2] - 1, ei[ok2]] = s15[ok2] == 1
    valid[iv[ok2] - 1, ei[ok2]] = ~np.isnan(s15[ok2])
    state, w15, valid = state[:n_t][:, roads], w15[:n_t][:, roads], valid[:n_t][:, roads]
    n_days = n_t / IPD
    res = {"synthetic": True, "test_intervals": [int(start), int(end)], "roads_evaluated": int(len(roads)),
           "reference": "true-state congestion events (datasets/derived/congestion_event_targets.parquet); alert positive "
                        "= any active alert on the road; label = event active at t or within the next 15 min",
           "prediction_model_version": pred.model_version, "variants": {}}
    for name, p in (("current_state_only_observed_hysteresis", None), ("current_plus_forecast_5_15_30", pred),
                    ("current_plus_forecast_15_only", pred)):
        svc = build_alert_service(ctx, p)
        if name.endswith("15_only"):
            svc.horizons = (15,)
        m = svc.alert_matrix(start, end)
        res["variants"][name] = score(m["any"][:, roads], state, w15, valid, n_days)
        print(name, json.dumps(res["variants"][name]["interval_level"]), round(time.time() - t0), flush=True)
    res["runtime_s"] = round(time.time() - t0, 1)
    G.write_text(OUT, json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
