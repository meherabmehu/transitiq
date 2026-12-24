"""Run the Phase 2B strategy matrix (paired design, common random numbers).

Usage: python experiments/phase2b/run_matrix.py --families main,adoption,q4,q5,stress,delay [--workers 3]
One job = (family, scenario, seed, demand multiplier) with all its variants sharing the 00:00-06:00 warm-up snapshot,
the same Poisson demand draws and the same incident schedule. Each job writes results/runs/<job>.csv (skipped if present).
"""

from __future__ import annotations

import argparse
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

RUNS = core.RESULTS / "runs"
SEEDS5, SEEDS3 = [42, 43, 44, 45, 46], [42, 43, 44]
_W = {}


def jobs(families: list[str]) -> list[dict]:
    J = []
    if "main" in families:
        for sc in ("S02", "S06", "S07"):
            for sd in SEEDS5:
                J.append({"family": "main", "scenario": sc, "seed": sd, "dm": 1.0, "variants":
                          [{"name": "base"}] + [{"name": s, "strategy": s, "adoption": 0.5, "epsilon": 0.15} for s in "ABCDEF"]})
    if "adoption" in families:
        for sc in ("S02", "S06"):
            for sd in SEEDS3:
                v = [{"name": f"{s}@{a}", "strategy": s, "adoption": a, "epsilon": 0.15} for s in "BCDEF" for a in (0.25, 0.75, 1.0)]
                v.append({"name": "A@1.0", "strategy": "A", "adoption": 1.0})
                J.append({"family": "adoption", "scenario": sc, "seed": sd, "dm": 1.0, "variants": v})
    if "q4" in families:
        for sc in ("S06", "S02"):
            for sd in SEEDS3:
                v = [{"name": f"F@1.0,eps={e}", "strategy": "F", "adoption": 1.0, "epsilon": e} for e in (0.0, 0.05, 0.10, 0.25, 0.5)]
                v += [{"name": f"E@1.0,w={w}", "strategy": "E", "adoption": 1.0, "ext_weight": w} for w in (0.0, 0.25, 0.5, 0.75)]
                J.append({"family": "q4", "scenario": sc, "seed": sd, "dm": 1.0, "variants": v})
    if "q5" in families:
        for sc in ("S06", "S02"):
            for sd in SEEDS3:
                v = [{"name": f"{s}@1.0,sigma={g}", "strategy": s, "adoption": 1.0, "epsilon": 0.15, "sigma": g}
                     for s in "CEF" for g in (0.1, 0.2, 0.3)]
                J.append({"family": "q5", "scenario": sc, "seed": sd, "dm": 1.0, "variants": v})
    if "stress" in families:
        for dmul in (1.1, 1.2):
            for sd in SEEDS3:
                J.append({"family": "stress", "scenario": "S02", "seed": sd, "dm": dmul, "variants":
                          [{"name": "base"}] + [{"name": s, "strategy": s, "adoption": 0.5, "epsilon": 0.15} for s in "BDEF"]})
    if "delay" in families:
        for sd in SEEDS3:
            J.append({"family": "delay", "scenario": "S06", "seed": sd, "dm": 1.0, "variants":
                      [{"name": f"{s}@0.5,delay={d}", "strategy": s, "adoption": 0.5, "epsilon": 0.15, "delay": d}
                       for s in "BEF" for d in (1, 3, 6)]})
    if "vdf" in families:  # sensitivity of coordination to the volume-delay steepness (cost model only; engine unchanged)
        for sc in ("S06", "S02"):
            for sd in SEEDS3:
                v = [{"name": f"{s}@1.0,bpr={a_}/{b_}", "strategy": s, "adoption": 1.0, "epsilon": 0.15, "bpr_alpha": a_, "bpr_beta": b_}
                     for s in "DEF" for a_, b_ in ((1.0, 4.0), (2.0, 2.0))]
                J.append({"family": "vdf", "scenario": sc, "seed": sd, "dm": 1.0, "variants": v})
    if "adopt10" in families:  # hardening P0-3: 10 % adoption
        for sc in ("S02", "S06"):
            for sd in SEEDS3:
                J.append({"family": "adopt10", "scenario": sc, "seed": sd, "dm": 1.0, "variants":
                          [{"name": f"{s}@0.1", "strategy": s, "adoption": 0.1, "epsilon": 0.15} for s in "BDEF"]})
    if "demand" in families:  # hardening P0-3: low demand and near-gridlock, 50 % and 100 % adoption
        for dmul in (0.8, 1.2):
            for sd in SEEDS3:
                v = [{"name": "base"}] + [{"name": f"{s}@{a}", "strategy": s, "adoption": a, "epsilon": 0.15} for s in "BDEF" for a in (0.5, 1.0)]
                J.append({"family": "demand", "scenario": "S02", "seed": sd, "dm": dmul, "variants": v})
    if "q5real" in families:  # hardening P1-4: realistic forecast errors from the ML residual profiles (S06, 100 % adoption)
        models = {"canonical": {"cond": "canonical"}, "jitter": {"cond": "jitter"},
                  "incident": {"cond": "canonical", "incident_aware": True}, "missing": {"cond": "missing_20pct"},
                  "delayed": {"cond": "delayed_10min"}, "over15": {"cond": "canonical", "bias_mult": 1.15},
                  "under15": {"cond": "canonical", "bias_mult": 0.85}, "spatial": {"cond": "jitter", "rho": 0.5}}
        fb = {"jitter+fallback": {"cond": "jitter", "fallback_rel_width": 0.25},
              "spatial+fallback": {"cond": "jitter", "rho": 0.5, "fallback_rel_width": 0.25}}
        for sd in SEEDS3:
            v = [{"name": f"{s}@1.0,err={k}", "strategy": s, "adoption": 1.0, "epsilon": 0.15, "err_model": em}
                 for s in "CEF" for k, em in models.items()]
            v += [{"name": f"{s}@1.0,err={k}", "strategy": s, "adoption": 1.0, "epsilon": 0.15, "err_model": em}
                  for s in "EF" for k, em in fb.items()]
            J.append({"family": "q5real", "scenario": "S06", "seed": sd, "dm": 1.0, "variants": v})
    for j in J:
        j["id"] = f"{j['family']}_{j['scenario']}_s{j['seed']}_dm{j['dm']}"
    return J


def world():
    if not _W:
        cfg, setup, routes = core.load_world()
        _W.update(cfg=cfg, setup=setup, routes=routes,
                  pred=core.Predictor(core.historical_profile(setup.net), setup.net.tff_s),
                  rid={r: i for i, r in enumerate(np.asarray(setup.net.road_id, str))})
    return _W


def alt_mask(routes, spec, n_edges):
    e = spec.get("incident_edge")
    if e is None:
        return None
    P = routes.paths
    uses = np.array([e in set(x.tolist()) for x in P.path_edges])
    ods = set(P.path_od[uses & routes.canon].tolist())
    on_aff, on_alt = np.zeros(n_edges, bool), np.zeros(n_edges, bool)
    for p, x in enumerate(P.path_edges):
        if P.path_od[p] in ods:
            if uses[p]:
                on_aff[x] = True
            elif routes.legal[p]:
                on_alt[x] = True
    return on_alt & ~on_aff


def run_job(job: dict) -> str:
    out = RUNS / f"{job['id']}.csv"
    keep = None
    if out.exists():
        prev = pd.read_csv(out)
        if "failed" not in prev or prev["failed"].isna().all():
            return f"skip {job['id']}"
        # retry only the failed variants (e.g. MemoryError on the shared machine); successful rows are kept
        bad = set(prev.loc[prev["failed"].notna(), "name"])
        keep = prev[prev["failed"].isna()].drop(columns=["failed"])
        job = {**job, "variants": [v for v in job["variants"] if v["name"] in bad]}
    t0 = time.time()
    W = world()
    cfg, setup, routes = W["cfg"], W["setup"], W["routes"]
    N = setup.net.n_edges
    spec = core.scenario_spec(job["scenario"], W["rid"])
    am = alt_mask(routes, spec, N)
    if am is not None:
        spec["alt_mask"] = am
    D = core.demand_draws(cfg, setup, job["seed"], job["dm"])
    snap = core.warmup(cfg, setup, routes, D, job["seed"])
    if am is not None:
        spec["alt_cap"] = snap.base_cap[am]
        spec["inc_cap"] = float(snap.base_cap[spec["incident_edge"]])
    rows, series, overs = [], [], {}
    for v in job["variants"]:
        try:
            r = core.run_variant(snap, cfg, setup, routes, D, spec, v, job["seed"], W["pred"])
        except Exception as exc:  # noqa: BLE001 - failed runs are reported, not hidden
            rows.append({"name": v["name"], "scenario_id": job["scenario"], "seed": job["seed"], "failed": repr(exc)})
            continue
        row = {**r["row"], "family": job["family"], "demand_mult": job["dm"], "job": job["id"]}
        rows.append(row)
        overs[v["name"]] = r["over_any"]
        if job["family"] in ("main", "stress"):
            s = r["series"]
            s["variant"], s["scenario_id"], s["seed"], s["demand_mult"] = v["name"], job["scenario"], job["seed"], job["dm"]
            series.append(s)
    if "base" in overs:
        excl = np.zeros(N, bool)
        if spec.get("incident_edge") is not None:
            excl[spec["incident_edge"]] = True
        for row in rows:
            if row.get("name") in overs and row["name"] != "base":
                row["secondary_overloaded_edges"] = int((overs[row["name"]] & ~overs["base"] & ~excl).sum())
                row["relieved_overloaded_edges"] = int((~overs[row["name"]] & overs["base"] & ~excl).sum())
    RUNS.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    if keep is not None:
        df = pd.concat([keep, df], ignore_index=True)
        series = []  # series of retried jobs are not rewritten
    df.to_csv(out, index=False)
    if series:
        pd.concat(series).to_csv(RUNS / f"{job['id']}_series.csv", index=False, float_format="%.3f")
    return f"done {job['id']} {time.time() - t0:.0f}s"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--families", default="main")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    J = jobs(a.families.split(","))
    print(f"{len(J)} jobs, {sum(len(j['variants']) for j in J)} variant runs", flush=True)
    with Pool(a.workers) as pool:
        for msg in pool.imap_unordered(run_job, J):
            print(time.strftime("%H:%M:%S"), msg, flush=True)


if __name__ == "__main__":
    main()
