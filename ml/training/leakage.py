"""Leakage audit for the Phase 2B model inputs (re-runs the Phase 1.6 checks and adds checks for derived features).

Thresholds are the Phase 1.6 ones (scripts/diagnostics/ml_readiness.py); nothing is loosened.
"""

from __future__ import annotations

import sys

import numpy as np

from ml.features.dataset import CANONICAL_DIR, HORIZONS, REPO, SIMULATOR_ONLY, Dataset, model_features

sys.path.insert(0, str(REPO))


def derived_feature_checks(ds: Dataset, day: int = 26, n_roads: int = 60, seed: int = 0) -> dict:
    """speed_hist_target_slot must equal the strictly-earlier same-day-type slot mean of the TARGET slot."""
    N, ipd = ds.n_edges, 288
    speed = ds.cols["speed_kph"].reshape(-1, N)
    wk = ds.cols["is_weekend"].reshape(-1, N)[::ipd, 0].astype(bool)
    rng = np.random.default_rng(seed)
    ok_rows = np.where(~ds.cols["is_junction_connector"][:N].astype(bool))[0]
    roads = rng.choice(ok_rows, size=min(n_roads, len(ok_rows)), replace=False)
    prev = [p for p in range(day) if wk[p] == wk[day]]
    expect = np.nanmean(speed[[p * ipd + j for p in prev for j in range(ipd)]].reshape(len(prev), ipd, N), axis=0)
    out = {}
    for h, k in HORIZONS.items():
        f = ds.feature("speed_hist_target_slot", h)
        t_rows = np.arange(day * ipd - k, (day + 1) * ipd - k)   # rows t whose target slot lies in `day`
        got = f.reshape(-1, N)[t_rows][:, roads]
        exp = expect[:, roads]
        m = ~np.isnan(got) & ~np.isnan(exp)
        y = ds.cols[f"target_speed_{h}min"]
        ok = ~np.isnan(f) & ~np.isnan(y)
        same_day = ds.shift_rows(ds.cols["speed_kph"], k)
        ok2 = ~np.isnan(f) & ~np.isnan(same_day)
        from scipy.stats import spearmanr
        sub = np.where(ok)[0][::50]
        out[f"{h}min"] = {
            "equals_earlier_days_target_slot_mean_share": round(float((np.abs(got[m] - exp[m]) < 1e-3).mean()), 6),
            "compared_cells": int(m.sum()),
            "share_equal_to_target": round(float((np.abs(f[ok] - y[ok]) < 1e-6).mean()), 6),
            "share_equal_to_observed_speed_at_t_plus_h": round(float((np.abs(f[ok2] - same_day[ok2]) < 1e-6).mean()), 6),
            "abs_spearman_vs_target": round(float(abs(spearmanr(f[sub], y[sub]).statistic)), 4),
        }
    checks = {h: v["equals_earlier_days_target_slot_mean_share"] > 0.999 and v["share_equal_to_target"] < 0.5
              and v["abs_spearman_vs_target"] < 0.999 for h, v in out.items()}
    return {"day_checked": day, "roads_checked": int(len(roads)), "details": out, "checks": checks,
            "rule": "derived feature = mean over strictly earlier days of the same day type (tolerance 1e-3 km/h); "
                    "< 50 % equal to the target; |Spearman| < 0.999 (Phase 1.6 thresholds)"}


def run(ds: Dataset) -> dict:
    from scripts.common import read_json
    from scripts.diagnostics.ml_readiness import leakage_tests

    feats = model_features()
    guard = sorted(set(feats) & SIMULATOR_ONLY)
    man = read_json(CANONICAL_DIR / "split_manifest.json")
    base = leakage_tests(ds.data_dir, man, man)
    der = derived_feature_checks(ds)
    passed = all(v is True or isinstance(v, str) for v in base["checks"].values()) and all(der["checks"].values()) and not guard
    return {"features_audited": feats, "simulator_only_columns_in_inputs": guard, "phase16_checks_rerun": base,
            "derived_feature_checks": der, "all_passed": bool(passed)}
