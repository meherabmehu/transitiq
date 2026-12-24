"""Phase 2B hardening: model audit, feature ablations and bounded tuning (validation only; test untouched).

    python ml/evaluation/ablation.py samples      # build cached row samples (ml/cache/, local-only)
    python ml/evaluation/ablation.py importance   # gain + permutation importance of the served models
    python ml/evaluation/ablation.py ablation     # feature-set ablations, 15-min horizon (+ 5/30 for finalists)
    python ml/evaluation/ablation.py tuning       # <= 12 XGBoost + <= 8 HGB configurations, fixed seed
Results: ml/evaluation/results/{audit_importance,ablation_results,tuning_results}.json. SYNTHETIC data.

Samples: canonical train days 1-21, 14,000 random rows per day (294,000; rows with a 15-min target); canonical
validation days 22-25, all rows; jitter validation days 22-25 of datasets/synthetic/v2_1_exp_signal_jitter (all
rows). The jitter dataset is used here as a robustness-VALIDATION condition; held-out robustness tests use new
seeds (ml/data/generate_signal_jitter.py --jitter-seed ...).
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
sys.path.insert(0, str(REPO / "backend"))

from ml import guard as G  # noqa: E402
from ml.features import dataset as D  # noqa: E402
from ml.features import sample as S  # noqa: E402

CACHE = REPO / "ml" / "cache"
RESULTS = REPO / "ml" / "evaluation" / "results"
SEED = 42
BASE = D.model_features()
XGB_PARAMS = dict(n_estimators=400, max_depth=8, learning_rate=0.08, subsample=0.8, colsample_bytree=0.8,
                  min_child_weight=20, objective="reg:absoluteerror", tree_method="hist", n_jobs=2)


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def samples() -> None:
    G.check_write_path(CACHE)
    CACHE.mkdir(parents=True, exist_ok=True)
    specs = {"canonical_train": (D.CANONICAL_DIR, list(range(0, 21)), 14000, D.DERIVED_TARGETS),
             "canonical_val": (D.CANONICAL_DIR, list(range(21, 25)), None, D.DERIVED_TARGETS),
             "jitter_val": (D.JITTER_DIR, list(range(21, 25)), None, D.JITTER_DIR / "congestion_event_targets.parquet"),
             # final-evaluation samples (never used for selection)
             "canonical_test": (D.CANONICAL_DIR, list(range(25, 30)), None, D.DERIVED_TARGETS),
             "jitter_test": (D.JITTER_DIR, list(range(25, 30)), None, D.JITTER_DIR / "congestion_event_targets.parquet")}
    if len(sys.argv) > 2:
        specs = {k: v for k, v in specs.items() if k in sys.argv[2:]}
    for name, (d, days, n, ev) in specs.items():
        p = CACHE / f"{name}.parquet"
        if p.exists():
            continue
        df = S.sample(d, days, n, SEED, with_events=ev)
        G.check_write_path(p)
        df.to_parquet(p, index=False)
        log(f"{name}: {len(df)} rows")


def load(name: str) -> pd.DataFrame:
    return pd.read_parquet(CACHE / f"{name}.parquet")


def fit(df: pd.DataFrame, feats: list[str], h: int, params: dict | None = None, seed: int = SEED):
    import xgboost as xgb

    y = df[D.TARGET_COL[h]].to_numpy()
    m = ~np.isnan(y)
    p = dict(XGB_PARAMS, **(params or {}))
    return xgb.XGBRegressor(random_state=seed, **p).fit(df.loc[m, S.columns_for(feats, h)].to_numpy(np.float32), y[m])


def evaluate(model, df: pd.DataFrame, feats: list[str], h: int) -> dict:
    y = df[D.TARGET_COL[h]].to_numpy()
    m = ~np.isnan(y)
    p = np.clip(model.predict(df.loc[m, S.columns_for(feats, h)].to_numpy(np.float32)), 0.5, df.loc[m, "free_flow_speed_kph"].to_numpy() * 1.1)
    e = p - y[m]
    r = y[m] / df.loc[m, "free_flow_speed_kph"].to_numpy()
    inc = df.loc[m, "incident_active"].to_numpy() > 0
    return {"mae": round(float(np.abs(e).mean()), 4), "rmse": round(float(np.sqrt((e ** 2).mean())), 4), "n": int(m.sum()),
            "mae_congested_target_ratio_lt_0.5": round(float(np.abs(e[r < 0.5]).mean()), 4),
            "mae_incident": round(float(np.abs(e[inc]).mean()), 4) if inc.any() else None, "n_incident": int(inc.sum())}


def baseline_mae(df: pd.DataFrame, h: int) -> dict:
    y = df[D.TARGET_COL[h]].to_numpy()
    s = df[f"speed_hist_target_slot_{h}"].to_numpy()
    p = df["speed_kph"].to_numpy()
    for c in ("speed_lag_5min", "speed_lag_10min", "speed_lag_15min"):
        p = np.where(np.isnan(p), df[c].to_numpy(), p)
    out = {}
    for n, v in (("same_slot_history_target_time", s), ("persistence", p)):
        m = ~np.isnan(y) & ~np.isnan(v)
        out[n] = {"mae": round(float(np.abs(v[m] - y[m]).mean()), 4), "n": int(m.sum())}
    return out


def importance() -> None:
    from app.services.prediction import _Xgb

    meta = json.loads((REPO / "models" / "prediction" / "pred-v2.1-2026.12.24" / "metadata.json").read_text(encoding="utf-8"))
    art = REPO / "models" / "prediction" / meta["model_version"]
    val = load("canonical_val")
    jit = load("jitter_val")
    rng = np.random.default_rng(SEED)
    out = {"model_version": meta["model_version"], "data": "canonical validation days 22-25 (100,000-row random subset); "
           "permutation = shuffle the column(s) across rows, MAE increase vs unpermuted", "horizons": {}}
    for h in (5, 15, 30):
        bst = _Xgb(art / meta["horizons"][str(h)]["file"])
        feats = meta["feature_order"]
        gain = bst.booster.get_score(importance_type="total_gain")
        tot = sum(gain.values())
        gain_named = {feats[int(k[1:])] if k.startswith("f") and k[1:].isdigit() else k: round(v / tot, 4) for k, v in gain.items()}
        res = {"gain_share": dict(sorted(gain_named.items(), key=lambda x: -x[1]))}
        for name, df in (("canonical_val", val), ("jitter_val", jit)):
            d = df[~np.isnan(df[D.TARGET_COL[h]])]
            d = d.iloc[rng.choice(len(d), size=min(100_000, len(d)), replace=False)]
            cols = S.columns_for(feats, h)
            X = d[cols].to_numpy(np.float32)
            y = d[D.TARGET_COL[h]].to_numpy()
            ffs = d["free_flow_speed_kph"].to_numpy()
            mae = lambda Z: float(np.abs(np.clip(bst.predict(Z), 0.5, ffs * 1.1) - y).mean())  # noqa: E731
            base = mae(X)
            perm = {}
            for j, f in enumerate(feats):
                Z = X.copy()
                Z[:, j] = Z[rng.permutation(len(Z)), j]
                perm[f] = round(mae(Z) - base, 4)
            grp = {}
            for g, fs in S.GROUPS.items():
                Z = X.copy()
                idx = rng.permutation(len(Z))
                for f in fs:
                    j = feats.index(f)
                    Z[:, j] = Z[idx, j]          # joint permutation keeps within-group relations
                grp[g] = round(mae(Z) - base, 4)
            res[name] = {"mae_unpermuted": round(base, 4), "n": int(len(y)),
                         "permutation_mae_increase": dict(sorted(perm.items(), key=lambda x: -x[1])),
                         "group_permutation_mae_increase": grp}
        # redundancy: absolute Spearman correlations >= 0.9 between inputs (canonical validation subset)
        sub = val[S.columns_for(feats, h)].sample(50_000, random_state=SEED)
        c = sub.rank().corr().abs()
        res["redundant_pairs_abs_spearman_ge_0.9"] = sorted(
            [(feats[i], feats[j], round(float(c.iloc[i, j]), 3)) for i in range(len(feats)) for j in range(i + 1, len(feats))
             if c.iloc[i, j] >= 0.9], key=lambda x: -x[2])
        out["horizons"][f"{h}min"] = res
        log(f"importance {h} done")
    G.write_json(RESULTS / "audit_importance.json", out)


def drop(fs: list[str], group: str) -> list[str]:
    return [f for f in fs if f not in S.GROUPS[group]]


FEATURE_SETS = {
    "A0_served_30": BASE,
    "A1_no_same_slot": drop(BASE, "same_slot_history"),
    "A2_no_time_of_day": drop(BASE, "time_of_day_calendar"),
    "A3_no_road_static": drop(BASE, "road_identity_static"),
    "A4_dynamics_only": [f for f in BASE if f in S.GROUPS["current_dynamics"] + S.GROUPS["neighbours"] + S.GROUPS["context_quality"]],
    "A5_same_slot_and_time_only": S.GROUPS["same_slot_history"] + S.GROUPS["time_of_day_calendar"] + S.GROUPS["road_identity_static"],
    "A6_plus_trends_rolling": BASE + ["speed_trend_15min", "speed_lag5_minus_lag10", "speed_roll_std_60min"],
    "A7_plus_neighbour_congestion": BASE + ["ratio_min_downstream", "ratio_min_upstream", "n_congested_neighbours"],
    "A8_plus_incident_severity": BASE + ["neighbour_incident", "incident_capacity_multiplier"],
    "A9_plus_quality_weather_demand": BASE + ["missing_share_60min", "rain_roll_60min", "network_mean_ratio", "network_ratio_trend_15min"],
    "A10_plus_hist_congestion_frequency": BASE + ["hist_congestion_frequency"],
    "A11_plus_all_new": BASE + S.NEW_FEATURES,
    "A12_no_same_slot_plus_all_new": drop(BASE, "same_slot_history") + S.NEW_FEATURES,
}


def ablation() -> None:
    tr, val, jit = load("canonical_train"), load("canonical_val"), load("jitter_val")
    out = {"train_rows": int(len(tr)), "model": "XGBoost " + json.dumps(XGB_PARAMS), "seed": SEED,
           "selection_rule": "promote a feature group only if canonical validation MAE improves by >= 0.005 km/h and "
                             "jitter-validation MAE does not get worse by more than 0.005 km/h",
           "baselines_15min": {"canonical_val": baseline_mae(val, 15), "jitter_val": baseline_mae(jit, 15)}, "sets": {}}
    for name, fs in FEATURE_SETS.items():
        t0 = time.time()
        m = fit(tr, fs, 15)
        out["sets"][name] = {"n_features": len(fs), "features": fs, "fit_s": round(time.time() - t0, 1),
                             "canonical_val_15min": evaluate(m, val, fs, 15), "jitter_val_15min": evaluate(m, jit, fs, 15)}
        log(f"{name}: {out['sets'][name]['canonical_val_15min']['mae']} / {out['sets'][name]['jitter_val_15min']['mae']}")
        G.write_json(RESULTS / "ablation_results.json", out)


def tuning() -> None:
    from sklearn.ensemble import HistGradientBoostingRegressor

    ab = json.loads((RESULTS / "ablation_results.json").read_text(encoding="utf-8"))
    feats = ab.get("promoted_features") or BASE
    tr, val, jit = load("canonical_train"), load("canonical_val"), load("jitter_val")
    rng = np.random.default_rng(SEED)
    out = {"feature_set": feats, "seed": SEED, "selection": "canonical validation MAE (15 min); robustness = jitter "
           "validation MAE reported, a config is eligible only if it is not worse than the default by > 0.005", "xgboost": [], "hgb": []}
    grid = []
    for _ in range(12):
        grid.append({"max_depth": int(rng.choice([6, 8, 10])), "learning_rate": float(rng.choice([0.05, 0.08, 0.12])),
                     "n_estimators": int(rng.choice([300, 400, 600])), "min_child_weight": int(rng.choice([5, 20, 50])),
                     "subsample": float(rng.choice([0.7, 0.8, 1.0])), "colsample_bytree": float(rng.choice([0.6, 0.8, 1.0]))})
    grid[0] = {}   # default
    for i, g in enumerate(grid):
        m = fit(tr, feats, 15, g)
        out["xgboost"].append({"config": g or "default", "canonical_val_15min": evaluate(m, val, feats, 15),
                               "jitter_val_15min": evaluate(m, jit, feats, 15)})
        log(f"xgb {i}: {out['xgboost'][-1]['canonical_val_15min']['mae']}")
        G.write_json(RESULTS / "tuning_results.json", out)
    y = tr[D.TARGET_COL[15]].to_numpy()
    mk = ~np.isnan(y)
    X = tr.loc[mk, S.columns_for(feats, 15)].to_numpy(np.float32)
    for i in range(8):
        g = {"max_leaf_nodes": int(rng.choice([31, 63, 127])), "learning_rate": float(rng.choice([0.05, 0.1, 0.15])),
             "max_iter": int(rng.choice([200, 300, 500])), "min_samples_leaf": int(rng.choice([20, 100, 300])),
             "l2_regularization": float(rng.choice([0.0, 1.0, 5.0]))}
        m = HistGradientBoostingRegressor(loss="absolute_error", early_stopping=False, random_state=SEED, **g).fit(X, y[mk])
        out["hgb"].append({"config": g, "canonical_val_15min": evaluate(m, val, feats, 15), "jitter_val_15min": evaluate(m, jit, feats, 15)})
        log(f"hgb {i}: {out['hgb'][-1]['canonical_val_15min']['mae']}")
        G.write_json(RESULTS / "tuning_results.json", out)


if __name__ == "__main__":
    {"samples": samples, "importance": importance, "ablation": ablation, "tuning": tuning}[sys.argv[1]]()
