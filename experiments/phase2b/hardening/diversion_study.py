"""Diversion root cause (P0-1) and assess-before-divert policy (P0-2). Simulation results only (synthetic V2.1).

For each of the 10 source roads of datasets/scenarios/diversion_scenarios.parquet and seeds 42-44:
  ref          incident x0.3 on the source road 08:00-10:00, no diversion
  fixed_s      same incident, s in {10, 20, 30, 50} % of the trips on the affected canonical paths moved to the dataset's
               alternative route of each OD (the method of the 70 network-impact pairs)
  adaptive_bpr app.intelligence.diversion.plan_diversion every 15 min (share in {0,10,20,30,50} %, spread over all legal
               alternatives of each OD, coordinated), pivot BPR cost only
  adaptive_q   same with the deterministic over-saturation queue term (queue_horizon_s = 1800)
All variants share the 08:00 warm-up snapshot, demand draws and incident (paired). Per-edge outputs are decomposed into
source edge / affected-route edges / alternative edges / other edges and measurement (08-10) / early recovery (10-10:30) /
late recovery (10:30-13:00).

Usage: python experiments/phase2b/hardening/diversion_study.py [--workers 2] [--seeds 42,43,44]
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import core  # noqa: E402
import impact  # noqa: E402
from app.intelligence import EdgeCostModel  # noqa: E402
from app.intelligence.diversion import plan_diversion  # noqa: E402

OUT = HERE / "results"
#: decision logs by variant name; module-level because run_variant deep-copies the engine (and its plan_cfg)
DECISION_LOGS: dict[str, list] = {}
START, DUR, REC = 96, 24, 36
SHARES = (0.1, 0.2, 0.3, 0.5)


class AdaptiveDivert(core.StrategyEngine):
    """Re-assesses the diversion every 15 min with plan_diversion and spreads it over the planned alternatives."""
    plan_cfg: dict = {}

    def split_demand(self, od_trips, edge_tt, closed):
        t = self.t_int
        pt = super().split_demand(od_trips, edge_tt, closed)
        c = self.plan_cfg
        if not (START <= t < START + DUR):
            return pt
        if (t - START) % 3 == 0:
            P = self.routes.paths
            src, alt = c["src"], c["alt"]
            flow_src = self.last_pt[src]  # this interval's undiverted flow on the source paths
            cm = EdgeCostModel(self.net.tff_s, self.base_cap * self.cap_mult_now, self.net.length_m, closed=closed)
            plan = plan_diversion([P.path_edges[p] for p in src], P.path_od[src], np.asarray(flow_src, float),
                                  [P.path_edges[p] for p in alt], P.path_od[alt], np.where(closed, np.inf, edge_tt),
                                  self.last_inflow_vph, cm, queue_horizon_s=c["queue_h"], horizon_s=1800.0)
            self.plan_now = plan
            DECISION_LOGS.setdefault(c["log_key"], []).append({"interval": t, "share": plan.share, "decision": plan.decision,
                             "predicted_saving_veh_h": plan.predicted_saving_veh_h,
                             "predicted_cost": {str(k): round(v, 3) for k, v in plan.predicted_cost_veh_h.items()}})
        plan = self.plan_now
        if plan.share <= 0:
            return pt
        P = self.routes.paths
        src, alt = c["src"], c["alt"]
        af = plan.alt_flow_veh
        for od in np.unique(P.path_od[src]):
            s_idx = src[P.path_od[src] == od]
            a_m = P.path_od[alt] == od
            if not a_m.any():
                continue
            w = af[a_m]
            if w.sum() <= 0:
                continue
            moved = pt[s_idx] * plan.share
            pt[s_idx] -= moved
            pt[alt[a_m]] += moved.sum() * w / w.sum()
        return pt


def categories(routes, e_src, moves_alt, n_e):
    P = routes.paths
    uses = np.array([e_src in set(x.tolist()) for x in P.path_edges])
    aff = np.zeros(n_e, bool)
    for p in np.nonzero(uses & routes.canon)[0]:
        aff[P.path_edges[p]] = True
    alt = np.zeros(n_e, bool)
    for a in moves_alt:
        alt[P.path_edges[a]] = True
    cat = np.full(n_e, "other", object)
    cat[alt & ~aff] = "alternative_only"
    cat[aff & alt] = "shared_affected_alternative"
    cat[aff & ~alt] = "affected_route_only"
    cat[e_src] = "source"
    return cat


def run_one(args):
    road, seed = args
    t0 = time.time()
    W = impact._world()
    cfg, setup, R = W["cfg"], W["setup"], W["routes"]
    net = setup.net
    N = net.n_edges
    div = pd.read_parquet(core.DATASETS / "scenarios" / "diversion_scenarios.parquet")
    d = div[div["source_road"] == road].iloc[0]
    cap = float(d["incident_capacity_multiplier"]) or 0.3
    e = W["rid"][road]
    D, snap = impact._snapshot(seed, START)
    moves = impact.build_moves(e, snap.last_tt, str(d["alternative_route_ids"]).split(";"))
    spec = {"scenario_id": "S11", "capacity": [(e, START, START + DUR, cap)], "closure": []}
    P = R.paths
    uses = np.array([e in set(x.tolist()) for x in P.path_edges])
    src = np.nonzero(uses & R.canon)[0]
    ods = set(P.path_od[src].tolist())
    alt_all = np.array([p for p in range(len(P.path_od)) if P.path_od[p] in ods and not uses[p] and R.legal[p]], int)
    cat = categories(R, e, [a for _, a in moves], N)
    runs = {}
    variants = [("ref", None)] + [(f"fixed_{int(s * 100)}", s) for s in SHARES] + [("adaptive_bpr", 0.0), ("adaptive_q", 1800.0)]
    for name, par in variants:
        s = copy.deepcopy(snap)
        if name.startswith("adaptive"):
            s.__class__ = AdaptiveDivert
            DECISION_LOGS[name] = []
            s.plan_cfg = {"src": src, "alt": alt_all, "queue_h": par, "log_key": name, "flow0": snap.last_pt[src]}
            s.plan_now = None
        else:
            s.__class__ = impact.DivertEngine
            s.moves, s.share, s.window = moves, (par or 0.0), (START, START + DUR)
        runs[name] = core.run_variant(s, cfg, setup, R, D, spec, {"name": name}, seed, None, t_start=START, t_eval=START,
                                      t_end=START + DUR + REC, keep_edges=True, t_dep_end=START + DUR)
    ref = runs["ref"]
    rows = []
    periods = {"measurement_08_10": slice(0, DUR), "recovery_10_1030": slice(DUR, DUR + 6), "recovery_1030_13": slice(DUR + 6, DUR + REC)}
    tau_ref = core.traverse(ref["TT"], P.path_edges, np.arange(START, START + DUR), START)
    for name, r in runs.items():
        if name == "ref":
            continue
        row = {"source_road": road, "seed": seed, "variant": name, "incident_context": d["incident_context"],
               "delta_TSTT_veh_h": r["row"]["TSTT_veh_h"] - ref["row"]["TSTT_veh_h"], "ref_TSTT_veh_h": ref["row"]["TSTT_veh_h"],
               "n_od_moves": len(moves), "max_conservation_residual": r["row"]["max_conservation_residual"]}
        docc = (r["occ"] - ref["occ"]) * 5 / 60  # veh.h per edge-interval
        for pn, sl in periods.items():
            row[f"dvh_{pn}"] = float(docc[sl].sum())
            for c in ("source", "affected_route_only", "shared_affected_alternative", "alternative_only", "other"):
                row[f"dvh_{pn}_{c}"] = float(docc[sl][:, cat == c].sum())
            row[f"dqueue_vh_{pn}"] = float(((r["queue"] - ref["queue"])[sl]).sum() * 5 / 60)
        st = r["storage"]
        full_i = (r["occ"] >= 0.9 * np.maximum(st, 1e-9)) & (st > 0)
        full_r = (ref["occ"] >= 0.9 * np.maximum(st, 1e-9)) & (st > 0)
        row["spillback_edge_intervals_delta"] = int(full_i.sum() - full_r.sum())
        row["spillback_alt_edge_intervals_delta"] = int(full_i[:, np.isin(cat, ["alternative_only", "shared_affected_alternative"])].sum()
                                                       - full_r[:, np.isin(cat, ["alternative_only", "shared_affected_alternative"])].sum())
        am = np.isin(cat, ["alternative_only", "shared_affected_alternative"])
        row["alt_max_vc_ref"] = float(ref["vc"][:DUR][:, am].max()) if am.any() else np.nan
        row["alt_max_vc"] = float(r["vc"][:DUR][:, am].max()) if am.any() else np.nan
        row["alt_vc_at_decision"] = float(ref["vc"][0][am].max()) if am.any() else np.nan
        row["source_vc_ref_mean"] = float(ref["vc"][:DUR, e].mean())
        dq = (r["queue"] - ref["queue"])[:DUR + 6].max(axis=0)
        k = int(np.argmax(dq))
        row["worst_edge"], row["worst_edge_category"], row["worst_edge_dqueue_veh"] = str(net.road_id[k]), cat[k], float(dq[k])
        row["worst_edge_controlled"] = bool(snap.is_ctrl[k])
        # moved trips, extra length and decision-time estimate error (fixed variants)
        moved = np.clip(ref["PT"][:DUR] - r["PT"][:DUR], 0, None)
        added = np.clip(r["PT"][:DUR] - ref["PT"][:DUR], 0, None)
        row["moved_trips"] = float(moved.sum())
        row["extra_veh_km"] = float((added * R.path_len_m).sum() / 1000 - (moved * R.path_len_m).sum() / 1000)
        if name.startswith("fixed") and moves:
            est_err, real_gain, est_gain = [], [], []
            tau_i = core.traverse(r["TT"], P.path_edges, np.arange(START, START + DUR), START)
            for j in range(DUR):
                obs = r["TT"][j - 1] if j > 0 else snap.last_tt
                for s_idx, a in moves[:200]:
                    sp = s_idx[0]
                    est_alt = float(obs[P.path_edges[a]].sum())
                    est_src = float(obs[P.path_edges[sp]].sum())
                    est_gain.append(est_src - est_alt)
                    real_gain.append(float(tau_ref[j, sp] - tau_i[j, a]))
                    est_err.append(est_alt - float(tau_i[j, a]))
            row["decision_alt_tt_error_s_mean"] = float(np.mean(est_err))
            row["decision_est_gain_s_mean"] = float(np.mean(est_gain))
            row["realised_gain_s_mean"] = float(np.mean(real_gain))
            row["share_moves_est_gain_positive"] = float(np.mean(np.array(est_gain) > 0))
            row["share_moves_realised_gain_positive"] = float(np.mean(np.array(real_gain) > 0))
            ov = []
            for s_idx, a in moves:
                se = set(P.path_edges[s_idx[0]].tolist()) - {e}
                ae = P.path_edges[a]
                ov.append(float(net.length_m[[x for x in ae if x in se]].sum() / max(net.length_m[ae].sum(), 1e-9)))
            row["alt_overlap_with_source_route_mean"] = float(np.mean(ov))
        if name.startswith("adaptive"):
            lg = DECISION_LOGS.get(name, [])
            row["adaptive_shares"] = json.dumps([x["share"] for x in lg])
            row["adaptive_no_diversion_share"] = float(np.mean([x["share"] == 0 for x in lg]))
            row["adaptive_predicted_saving_veh_h_first"] = lg[0]["predicted_saving_veh_h"] if lg else np.nan
            row["adaptive_log"] = json.dumps(lg)
        rows.append(row)
    pd.DataFrame(rows).to_csv(OUT / "runs" / f"div_{road}_s{seed}.csv", index=False)
    ser = pd.DataFrame({"interval": np.arange(START, START + DUR + REC), **{n: r["series"]["veh_h"].to_numpy() for n, r in runs.items()}})
    ser.to_csv(OUT / "runs" / f"div_{road}_s{seed}_series.csv", index=False, float_format="%.3f")
    return f"{road} s{seed} {time.time() - t0:.0f}s"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--seeds", default="42,43,44")
    a = ap.parse_args()
    (OUT / "runs").mkdir(parents=True, exist_ok=True)
    roads = pd.read_parquet(core.DATASETS / "scenarios" / "diversion_scenarios.parquet")["source_road"].drop_duplicates().tolist()
    jobs = [(r, int(s)) for s in a.seeds.split(",") for r in roads if not (OUT / "runs" / f"div_{r}_s{s}.csv").exists()]
    print(len(jobs), "jobs", flush=True)
    with Pool(a.workers) as p:
        for m in p.imap_unordered(run_one, jobs):
            print(time.strftime("%H:%M:%S"), m, flush=True)


if __name__ == "__main__":
    main()
