"""Issue 13: multi-seed signal-jitter augmentation vs canonical-only vs no-same-slot models (15 min; all horizons
for the promoted candidate).

    python ml/evaluation/augmentation.py samples    # cache row samples of the seed datasets
    python ml/evaluation/augmentation.py compare    # ml/evaluation/results/augmentation_results.json
    python ml/evaluation/augmentation.py promote    # only if the pre-registered rule holds: new models/prediction/<v>/

Seeds (all with simulation seed 42, independent signal-perturbation streams):
  training augmentation  datasets/synthetic/v2_1_exp_jitter_s2101, v2_1_exp_jitter_s2102  (train days 1-21 only)
  robustness validation  datasets/synthetic/v2_1_exp_signal_jitter (jitter seed 1313, validation days 22-25)
  held-out robustness    datasets/synthetic/v2_1_exp_jitter_s2199 (test days 26-30; never used for any choice)
Pre-registered promotion rule (validation only): mean of (canonical-val MAE, jitter-1313-val MAE) improves by >= 3 %
AND canonical-val MAE does not worsen by more than 3 %. SYNTHETIC data.
"""

from __future__ import annotations

import hashlib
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
from ml.evaluation.ablation import BASE, CACHE, RESULTS, SEED, drop, evaluate, fit, load  # noqa: E402
from ml.features import dataset as D  # noqa: E402
from ml.features import sample as S  # noqa: E402

SYN = REPO / "datasets" / "synthetic"
TRAIN_SEEDS, HOLDOUT_SEED = (2101, 2102), 2199
PER_SOURCE = 98_000            # 3 sources x 98,000 = 294,000 rows (same budget as the canonical-only sample)
NEW_VERSION = "pred-v2.1-aug-2026.12.25"


def seed_dir(s: int) -> Path:
    return SYN / f"v2_1_exp_jitter_s{s}"


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def samples() -> None:
    G.check_write_path(CACHE)
    for s in TRAIN_SEEDS:
        p = CACHE / f"jitter_s{s}_train.parquet"
        if not p.exists() and (seed_dir(s) / "traffic_features.parquet").exists():
            S.sample(seed_dir(s), list(range(21)), PER_SOURCE // 21 + 1, SEED + s).to_parquet(G.check_write_path(p), index=False)
            log(f"seed {s} train sample written")
    p = CACHE / f"jitter_s{HOLDOUT_SEED}_test.parquet"
    if not p.exists() and (seed_dir(HOLDOUT_SEED) / "traffic_features.parquet").exists():
        ev = seed_dir(HOLDOUT_SEED) / "congestion_event_targets.parquet"
        S.sample(seed_dir(HOLDOUT_SEED), list(range(25, 30)), None, SEED, with_events=ev if ev.exists() else None).to_parquet(G.check_write_path(p), index=False)
        log("holdout test sample written")


def train_sets() -> dict[str, pd.DataFrame]:
    can = load("canonical_train")
    rng = np.random.default_rng(SEED)
    aug = [can.iloc[np.sort(rng.choice(len(can), PER_SOURCE, replace=False))]]
    for s in TRAIN_SEEDS:
        j = load(f"jitter_s{s}_train")
        aug.append(j.iloc[np.sort(rng.choice(len(j), min(PER_SOURCE, len(j)), replace=False))])
    return {"canonical_only": can, "jitter_augmented": pd.concat(aug, ignore_index=True)}


VARIANTS = {"same_slot_on": BASE, "no_same_slot": drop(BASE, "same_slot_history")}


def compare() -> None:
    sets = train_sets()
    val, jval = load("canonical_val"), load("jitter_val")
    tests = {"canonical_test": "canonical_test", "jitter_s1313_test": "jitter_test", f"jitter_s{HOLDOUT_SEED}_test_holdout": f"jitter_s{HOLDOUT_SEED}_test"}
    out = {"synthetic": True, "train_rows": {k: int(len(v)) for k, v in sets.items()}, "horizon_min": 15,
           "rule": "promote if mean(canonical-val, jitter-val) MAE improves >= 3 % and canonical-val MAE worsens <= 3 % "
                   "(reference: canonical_only/same_slot_on)", "models": {}}
    models = {}
    for tn, tr in sets.items():
        for vn, fs in VARIANTS.items():
            k = f"{tn}/{vn}"
            m = fit(tr, fs, 15)
            models[k] = (m, fs)
            out["models"][k] = {"canonical_val": evaluate(m, val, fs, 15), "jitter_s1313_val": evaluate(m, jval, fs, 15)}
            log(f"{k}: {out['models'][k]['canonical_val']['mae']} / {out['models'][k]['jitter_s1313_val']['mae']}")
    del val, jval
    for name, cache in tests.items():
        if not (CACHE / f"{cache}.parquet").exists():
            continue
        df = load(cache)
        for k, (m, fs) in models.items():
            out["models"][k][name] = evaluate(m, df, fs, 15)
        del df
    ref = out["models"]["canonical_only/same_slot_on"]
    score = lambda r: (r["canonical_val"]["mae"] + r["jitter_s1313_val"]["mae"]) / 2  # noqa: E731
    dec = {}
    for k, r in out["models"].items():
        imp = 1 - score(r) / score(ref)
        worse = r["canonical_val"]["mae"] / ref["canonical_val"]["mae"] - 1
        dec[k] = {"mean_val_mae": round(score(r), 4), "improvement_vs_reference": round(imp, 4),
                  "canonical_val_change": round(worse, 4), "eligible": bool(imp >= 0.03 and worse <= 0.03)}
    out["decision"] = dec
    elig = [k for k, v in dec.items() if v["eligible"]]
    out["promote"] = max(elig, key=lambda k: dec[k]["improvement_vs_reference"]) if elig else None
    G.write_json(RESULTS / "augmentation_results.json", out)
    log(f"promote: {out['promote']}")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for c in iter(lambda: fh.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def promote() -> None:
    """Train all horizons of the promoted variant on 600,000 rows and write a new artifact version (old kept)."""
    res = json.loads((RESULTS / "augmentation_results.json").read_text(encoding="utf-8"))
    if not res.get("promote"):
        log("no variant met the promotion rule; nothing written")
        return
    tn, vn = res["promote"].split("/")
    fs = VARIANTS[vn]
    if fs != BASE:
        log("promoted variant changes the served feature set; the service supports only the 30 served inputs")
    rng = np.random.default_rng(SEED)
    parts = []
    srcs = [("canonical", D.CANONICAL_DIR)] + ([(f"jitter_s{s}", seed_dir(s)) for s in TRAIN_SEEDS] if tn == "jitter_augmented" else [])
    per = 600_000 // len(srcs)
    for i, (n, d) in enumerate(srcs):
        parts.append(S.sample(d, list(range(21)), per // 21 + 1, SEED + 7 + i))
        log(f"sampled {n}")
    tr = pd.concat(parts, ignore_index=True)
    art = G.check_write_path(REPO / "models" / "prediction" / NEW_VERSION)
    art.mkdir(parents=True, exist_ok=True)
    old = json.loads((REPO / "models" / "prediction" / "pred-v2.1-2026.12.24" / "metadata.json").read_text(encoding="utf-8"))
    val, jval = load("canonical_val"), load("jitter_val")
    meta = {k: old[k] for k in ("dataset_version", "synthetic", "feature_order", "derived_features", "simulator_only_columns_excluded",
                                "row_filter", "output_range_kph", "interval_groups")}
    meta.update({"model_version": NEW_VERSION, "created_by": "ml/evaluation/augmentation.py promote", "seed": SEED,
                 "feature_order": fs, "training_variant": res["promote"],
                 "training_data": {n: {"dir": str(d.relative_to(REPO)).replace("\\", "/"),
                                       "traffic_features_sha256": sha256(d / "traffic_features.parquet"),
                                       "traffic_targets_sha256": sha256(d / "traffic_targets.parquet"),
                                       "rows_sampled": int(len(pt))} for (n, d), pt in zip(srcs, parts)},
                 "dataset_manifest_sha256": old["dataset_manifest_sha256"], "operational_manifest_sha256": old["operational_manifest_sha256"],
                 "training_config": {"rows": int(len(tr)), "xgboost": "reg:absoluteerror, 400 trees, depth 8, lr 0.08, subsample 0.8, colsample 0.8, nthread 2"},
                 "previous_version": old["model_version"], "horizons": {}})
    for h in (5, 15, 30):
        m = fit(tr, fs, h)
        f = f"xgboost_{h}min.ubj"
        m.get_booster().save_model(str(G.check_write_path(art / f)))
        # conformal 90 / 80 % half widths per current ratio group on canonical validation (as the served version)
        y = val[D.TARGET_COL[h]].to_numpy()
        mk = ~np.isnan(y)
        p = np.clip(m.predict(val.loc[mk, S.columns_for(fs, h)].to_numpy(np.float32)), 0.5, val.loc[mk, "free_flow_speed_kph"].to_numpy() * 1.1)
        r = val.loc[mk, "speed_ratio"].to_numpy()
        g = np.full(len(r), 4)
        for i, (lo, hi) in enumerate(((0.75, 9.0), (0.5, 0.75), (0.3, 0.5), (-1.0, 0.3))):
            g[(r >= lo) & (r < hi)] = i
        a = np.abs(p - y[mk])
        ints = {}
        for cov in (0.8, 0.9):
            ints[f"{int(cov * 100)}pct"] = {str(k): round(float(np.sort(a[g == k])[min((g == k).sum() - 1, int(np.ceil(((g == k).sum() + 1) * cov)) - 1)]), 4)
                                            for k in range(5)}
        meta["horizons"][str(h)] = {"selected": "xgboost", "model_type": "xgboost_ubj", "file": f, "file_sha256": sha256(art / f),
                                    "intervals": ints, "validation_mae_common_rows": round(float(a.mean()), 4),
                                    "jitter_val_mae": evaluate(m, jval, fs, h)["mae"]}
        log(f"promoted {h} min: val {meta['horizons'][str(h)]['validation_mae_common_rows']}")
    meta["artifact_bytes"] = {p.name: p.stat().st_size for p in art.iterdir() if p.suffix == ".ubj"}
    G.write_json(art / "metadata.json", meta)


if __name__ == "__main__":
    {"samples": samples, "compare": compare, "promote": promote}[sys.argv[1]]()
