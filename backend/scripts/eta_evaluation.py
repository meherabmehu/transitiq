"""ETA reliability evaluation (F04, requirement C2) on the synthetic V2.1 history.

For a fixed sample of zone OD pairs x departure intervals on TRAIN-period and TEST-period days,
the script computes the ETA the routing engine serves at departure (strategy C route: the
fastest route on predicted travel times; time-dependent ETA of ``RoutingEngine.eta``) and the
REALISED traversal time of the same route through the following 5-minute intervals using the
simulator's true edge travel times (``true_travel_time_sec``).

Simulator-only columns (``true_*``) are read here for EVALUATION ONLY: they define the realised
time and an evaluation-only queue-trend label. They are never inputs of the ETA or of the
correction; the correction uses only operational inputs available at departure (the observed
route travel-time index now and 15 minutes earlier).

Strata: operational route condition at departure (free / congested-growing /
congested-clearing / congested-stable), simulator queue trend on the route (evaluation label),
route length band and trip-duration band (forecast horizon actually used).

Correction experiment: a multiplicative factor per operational condition (median of
realised / ETA) is estimated on TRAIN days only and evaluated on TEST days. The ETA band
(ETA / 1.14 .. ETA / 0.94, widened by the forecast interval) is checked for coverage.

Run from ``backend/``::

    ../.venv/Scripts/python.exe scripts/eta_evaluation.py [--predictor] [--ods 50] [--step-min 20]

Writes ``backend/docs/results/eta_evaluation.json``. All numbers describe the synthetic
simulator, not real-world Dhaka ETA accuracy.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings  # noqa: E402
from app.data.context import INTERVALS_PER_DAY, load_context  # noqa: E402
from app.routing.graph import RoutingGraph  # noqa: E402
from app.services import routing as R  # noqa: E402
from app.services.routing import RoutingEngine  # noqa: E402
from app.services.state import TrafficState  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "docs" / "results" / "eta_evaluation.json"
# 2026-09-01 is a Tuesday; Friday is the weekly day off in Dhaka (days 3, 10, 17, 24)
TRAIN_DAYS = (7, 10, 14, 16, 20)      # 8, 11 (Fri), 15, 17, 21 September: inside the train split
TEST_DAYS = (25, 26, 27, 28, 29)      # 26-30 September: the test split
FIRST_DEP, LAST_DEP = 6 * 12, 21 * 12 + 8    # 06:00 .. 21:40
FREE_TTI = 1.3                         # route travel-time index below which the route is "free"
TREND = 0.05                           # +-5 % change of the route index over 15 min = growing / clearing
SEED = 42


def q(a, p):
    a = np.asarray(a, float)
    a = a[np.isfinite(a)]
    return None if len(a) == 0 else round(float(np.percentile(a, p)), 4)


def metrics(df: pd.DataFrame, eta_col: str = "eta", low_col: str = "low", high_col: str = "high") -> dict:
    if len(df) == 0:
        return {"n": 0}
    err = df[eta_col] - df["realised"]
    pct = err / df["realised"]
    return {
        "n": int(len(df)),
        "bias_pct": round(float(pct.mean()) * 100, 2),
        "median_signed_pct": round(float(pct.median()) * 100, 2),
        "mae_s": round(float(err.abs().mean()), 1),
        "mape_pct": round(float(pct.abs().mean()) * 100, 2),
        "p90_abs_err_s": round(float(err.abs().quantile(0.9)), 1),
        "p90_abs_pct": round(float(pct.abs().quantile(0.9)) * 100, 2),
        "band_coverage": round(float(((df["realised"] >= df[low_col]) & (df["realised"] <= df[high_col])).mean()), 4),
        "realised_above_band": round(float((df["realised"] > df[high_col]).mean()), 4),
        "realised_below_band": round(float((df["realised"] < df[low_col]).mean()), 4),
    }


def by(df: pd.DataFrame, col: str, **kw) -> dict:
    return {str(k): metrics(g, **kw) for k, g in df.groupby(col, observed=True)}


def true_arrays(ctx, day: int) -> tuple[np.ndarray, np.ndarray]:
    """(true travel time s, true queue veh), shape (288, n_edges); evaluation only."""
    pf = ctx._parquet("historical_traffic")
    with ctx._pf_lock:
        t = pf.read_row_group(day, columns=["true_travel_time_sec", "true_queue_vehicles"])
    n = ctx.n_edges
    tt = t.column("true_travel_time_sec").to_numpy(zero_copy_only=False).astype(float).reshape(INTERVALS_PER_DAY, n)
    qv = t.column("true_queue_vehicles").to_numpy(zero_copy_only=False).astype(float).reshape(INTERVALS_PER_DAY, n)
    return tt, qv


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictor", action="store_true", help="attach the prediction service (as served)")
    ap.add_argument("--ods", type=int, default=50)
    ap.add_argument("--step-min", type=int, default=20)
    ap.add_argument("--days", type=int, default=0, help="limit days per split (0 = all)")
    a = ap.parse_args()
    t_start = time.perf_counter()
    ctx = load_context(Settings(_env_file=None, replay_speed=0, dataset_cache_days=2))
    g = RoutingGraph(ctx)
    st = TrafficState(ctx, g.length_m, g.tff_s)
    eng = RoutingEngine(ctx, g, st)
    eng.eta_correction = None              # evaluate the uncorrected ETA
    model_label = "none (current observed times on every edge)"
    if a.predictor:
        from app.services.prediction import build_prediction_service

        svc = build_prediction_service(ctx)
        eng.predictor = svc.predict_arrays
        model_label = f"prediction service {getattr(svc, 'model_version', '?')}"
    alt = ctx.table("datasets/derived/alternative_paths.parquet")
    ods = alt[["origin_node", "destination_node"]].drop_duplicates().astype("int64").to_numpy()
    rng = np.random.default_rng(SEED)
    ods = ods[rng.choice(len(ods), size=min(a.ods, len(ods)), replace=False)]
    step = max(1, a.step_min // 5)
    tff = g.tff_s
    rows = []
    days = [("train", d) for d in TRAIN_DAYS[: a.days or None]] + [("test", d) for d in TEST_DAYS[: a.days or None]]
    for split, day in days:
        tt_true, q_true = true_arrays(ctx, day)
        nxt = true_arrays(ctx, day + 1) if day + 1 < ctx.n_intervals // INTERVALS_PER_DAY else None
        tt_all = tt_true if nxt is None else np.vstack([tt_true, nxt[0]])
        q_all = q_true if nxt is None else np.vstack([q_true, nxt[1]])
        for k in range(FIRST_DEP, LAST_DEP + 1, step):
            i = day * INTERVALS_PER_DAY + k
            snap = st.snapshot(i)
            prev = st.snapshot(i - 3)
            closed = frozenset(int(x) for x in np.flatnonzero(snap.closed))
            w, _ = eng.weights("C", i)
            for o, d in ods:
                r = g.shortest(int(o), int(d), w, banned_edges=closed)
                if r is None:
                    continue
                e = list(r.edges)
                info = eng.eta(r.edges, i)
                # realised traversal on true times, entering each edge in the interval reached
                t, blocked = 0.0, False
                for x in e:
                    kk = k + int(t // 300)
                    if kk >= len(tt_all):
                        blocked = True
                        break
                    v = tt_all[kk, x]
                    if not (math.isfinite(v) and v > 0):
                        blocked = True
                        break
                    t += float(v)
                tti_now = float(np.sum(snap.tt_route[e]) / np.sum(tff[e]))
                tti_prev = float(np.sum(prev.tt_route[e]) / np.sum(tff[e]))
                trend = tti_now / tti_prev - 1 if math.isfinite(tti_prev) and tti_prev > 0 else 0.0
                if tti_now < FREE_TTI:
                    cond = "free"
                elif trend > TREND:
                    cond = "congested_growing"
                elif trend < -TREND:
                    cond = "congested_clearing"
                else:
                    cond = "congested_stable"
                qn, qp = float(np.nansum(q_all[k, e])), float(np.nansum(q_all[max(k - 3, 0), e]))
                qtrend = "queue_growing" if qn > qp * 1.1 + 1 else ("queue_clearing" if qn < qp * 0.9 - 1 else "queue_steady")
                rows.append({"split": split, "day": day, "interval": i, "o": int(o), "d": int(d),
                             "eta": info["eta_s"], "low": info["eta_low_s"], "high": info["eta_high_s"],
                             "realised": t if not blocked else np.nan, "blocked": blocked,
                             "distance_m": float(g.length_m[e].sum()), "n_edges": len(e), "tti_now": tti_now,
                             "trend": trend, "condition": cond, "queue_trend_sim": qtrend,
                             "observed_share": info["observed_share"], "sources": "|".join(info["sources"])})
        print(f"{split} day {day} done, rows {len(rows)}, {time.perf_counter() - t_start:.0f} s", flush=True)
    df = pd.DataFrame(rows)
    blocked = int(df["blocked"].sum())
    df = df[~df["blocked"]].copy()
    df["length_band"] = pd.cut(df["distance_m"], [0, 3000, 6000, 1e9], labels=["<3 km", "3-6 km", ">6 km"])
    df["duration_band"] = pd.cut(df["realised"], [0, 600, 1350, 1e9], labels=["<10 min", "10-22.5 min", ">22.5 min"])
    tr, te = df[df.split == "train"], df[df.split == "test"]

    # correction: median realised / ETA per operational condition, TRAIN days only
    ratio = (tr["realised"] / tr["eta"])
    factors = ratio.groupby(tr["condition"]).median().round(4).to_dict()
    counts = tr["condition"].value_counts().to_dict()
    glob = float(ratio.median())

    def corrected(part: pd.DataFrame, fac: dict) -> pd.DataFrame:
        f = part["condition"].map(fac).fillna(1.0).to_numpy()
        out = part.copy()
        out["eta_c"], out["low_c"], out["high_c"] = part["eta"] * f, part["low"] * f, part["high"] * f
        return out

    te_c = corrected(te, factors)
    tr_c = corrected(tr, factors)
    te_g = corrected(te, {c: glob for c in factors})
    base, corr, corr_g = metrics(te), metrics(te_c, "eta_c", "low_c", "high_c"), metrics(te_g, "eta_c", "low_c", "high_c")
    improves = corr["mae_s"] < base["mae_s"] and abs(corr["bias_pct"]) <= abs(base["bias_pct"])
    res = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "command": "cd backend && ../.venv/Scripts/python.exe scripts/eta_evaluation.py" + (" --predictor" if a.predictor else ""),
        "dataset": ctx.version, "synthetic": True,
        "eta_model": "RoutingEngine.eta (time-dependent; strategy C route on predicted times)",
        "prediction": model_label,
        "sample": {"od_pairs": int(len(ods)), "seed": SEED, "departure_step_min": a.step_min,
                   "departures": "06:00-21:40", "train_days": list(TRAIN_DAYS[: a.days or None]),
                   "test_days": list(TEST_DAYS[: a.days or None]), "trips": int(len(df)),
                   "trips_blocked_or_beyond_history": blocked},
        "definitions": {
            "realised": "traversal of the served route on simulator true edge times, entering each edge in the 5-min "
                        "interval reached (evaluation only)",
            "error": "ETA - realised (positive = ETA too long)",
            "condition": f"operational, at departure: route index TTI = sum(current routing time)/sum(free-flow); free if "
                         f"TTI < {FREE_TTI}; otherwise growing / clearing if TTI changed by more than +-{TREND:.0%} over "
                         "the last 15 min, else stable",
            "queue_trend_sim": "evaluation-only label: simulator queue on the route edges now vs 15 min earlier "
                               "(+-10 % and 1 vehicle)",
            "band": "eta_low_s .. eta_high_s as served (ETA/1.14 .. ETA/0.94, widened by the forecast interval)",
        },
        "train": {"overall": metrics(tr), "by_condition": by(tr, "condition")},
        "test": {"overall": base, "by_condition": by(te, "condition"), "by_queue_trend_sim": by(te, "queue_trend_sim"),
                 "by_length_band": by(te, "length_band"), "by_duration_band": by(te, "duration_band")},
        "correction": {
            "method": "multiplicative factor per operational condition = median(realised / ETA) on train days",
            "factors": factors, "train_counts": {k: int(v) for k, v in counts.items()},
            "global_factor": round(glob, 4),
            "test_before": base, "test_after_condition_factors": corr, "test_after_global_factor": corr_g,
            "test_after_by_condition": by(te_c, "condition", eta_col="eta_c", low_col="low_c", high_col="high_c"),
            "train_after": metrics(tr_c, "eta_c", "low_c", "high_c"),
            "improves_test_mae_and_bias": bool(improves),
        },
        "runtime_s": round(time.perf_counter() - t_start, 1),
        "limitations": ["synthetic simulator data only; no real-world ETA accuracy is claimed",
                        "the route is fixed at departure (no en-route rerouting)",
                        "true times are the simulator's 5-min edge travel times; within-interval dynamics are not resolved"],
    }
    out = Path(a.__dict__.get("out") or OUT)
    prev = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
    key = "with_prediction_service" if a.predictor else "current_times_only"
    prev[key] = res
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(prev, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("sample", "test", "correction")}, indent=1, default=str))


if __name__ == "__main__":
    main()
