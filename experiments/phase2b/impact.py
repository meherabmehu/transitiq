"""Network-impact what-if of a traffic diversion (paired reference vs intervention, active engine).

``assess_diversion(source_road_id, diversion_pct, start_interval, duration_intervals, seed)`` runs, from a shared warm-up
snapshot at ``start_interval``, (a) the reference: capacity incident on the source road, no diversion, and (b) the
intervention: the same incident and ``diversion_pct`` % of the trips on the affected OD paths (canonical paths through the
source road) moved to one legal alternative per OD (explicit route ids, or the OD's legal route avoiding the source road
with the lowest current travel time). Identical seed, demand draws, incident and initial state. Simulation result only.

Batch mode reruns the 70 matched pairs of datasets/scenarios/network_impact_pairs.parquet:
    python experiments/phase2b/impact.py --pairs [--seeds 42]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

_W: dict = {}
_SNAP: dict = {}


def _world():
    if not _W:
        cfg, setup, routes = core.load_world()
        _W.update(cfg=cfg, setup=setup, routes=routes, rid={r: i for i, r in enumerate(np.asarray(setup.net.road_id, str))})
        alt = pd.read_parquet(core.DATASETS / "derived" / "alternative_paths.parquet").set_index("route_id")
        key = {(int(o), tuple(map(int, e))): p for p, (o, e) in enumerate(zip(routes.paths.path_od, routes.paths.path_edges))}
        _W["route_id_to_path"] = {}
        for rid_, r in alt.iterrows():
            ids = r["ordered_edge_ids"].split(";")
            if all(x in _W["rid"] for x in ids):
                e = tuple(_W["rid"][x] for x in ids)
                o = routes.od_ids.index(r["od_id"]) if r["od_id"] in routes.od_ids else -1
                if (o, e) in key:
                    _W["route_id_to_path"][rid_] = key[(o, e)]
    return _W


class DivertEngine(core.StrategyEngine):
    moves: list = []
    share: float = 0.0
    window: tuple = (0, 0)

    def split_demand(self, od_trips, edge_tt, closed):
        t = self.t_int
        pt = super().split_demand(od_trips, edge_tt, closed)
        if self.share > 0 and self.window[0] <= t < self.window[1]:
            for src, alt in self.moves:
                moved = pt[src] * self.share
                pt[src] -= moved
                pt[alt] += moved.sum()
        return pt


def _snapshot(seed: int, start: int):
    k = (seed, start)
    if k not in _SNAP:
        W = _world()
        D = core.demand_draws(W["cfg"], W["setup"], seed, 1.0, t_end=core.IPD)
        if len(_SNAP) > 4:
            _SNAP.clear()
        _SNAP[k] = (D, core.warmup(W["cfg"], W["setup"], W["routes"], D, seed, until=start))
    return _SNAP[k]


def build_moves(source_edge: int, last_tt: np.ndarray, alternative_route_ids: list[str] | None = None):
    W = _world()
    R = W["routes"]
    P = R.paths
    uses = np.array([source_edge in set(x.tolist()) for x in P.path_edges])
    moves = []
    if alternative_route_ids:
        for rid_ in alternative_route_ids:
            pa = W["route_id_to_path"].get(rid_)
            if pa is None or uses[pa] or not R.legal[pa]:
                continue
            src = np.nonzero((P.path_od == P.path_od[pa]) & uses & R.canon)[0]
            if len(src):
                moves.append((src, int(pa)))
        return moves
    for od in np.unique(P.path_od[uses & R.canon]):
        src = np.nonzero((P.path_od == od) & uses & R.canon)[0]
        cand = np.nonzero((P.path_od == od) & ~uses & R.legal)[0]
        if len(cand):
            c = np.array([last_tt[P.path_edges[p]].sum() for p in cand])
            moves.append((src, int(cand[int(np.argmin(c))])))
    return moves


def assess_diversion(source_road_id: str, diversion_pct: float, start_interval: int = 96, duration_intervals: int = 24,
                     seed: int = 42, capacity_multiplier: float = 0.3, recovery_intervals: int = 36,
                     alternative_route_ids: list[str] | None = None) -> dict:
    """What-if of diverting ``diversion_pct`` % of the affected trips away from ``source_road_id`` (see module docstring).

    Returns a JSON-serialisable dict (veh.h, min, counts). Raises ValueError for unknown roads or invalid arguments.
    """
    t0 = time.time()
    W = _world()
    if source_road_id not in W["rid"]:
        raise ValueError(f"unknown source road {source_road_id!r} (not in the simulation network)")
    if not (0 <= diversion_pct <= 100) or not (1 <= start_interval < 250) or duration_intervals < 1 or not (0 <= capacity_multiplier <= 1):
        raise ValueError("invalid arguments")
    e = W["rid"][source_road_id]
    cfg, setup, routes = W["cfg"], W["setup"], W["routes"]
    end = min(start_interval + duration_intervals, core.IPD - 1)
    t_end = min(end + recovery_intervals, core.IPD)
    D, snap = _snapshot(seed, start_interval)
    moves = build_moves(e, snap.last_tt, alternative_route_ids)
    spec = {"scenario_id": "S11", "capacity": [(e, start_interval, end, capacity_multiplier)], "closure": []}
    out = {}
    for name, share in (("reference", 0.0), ("intervention", diversion_pct / 100.0)):
        s = __import__("copy").deepcopy(snap)
        s.__class__ = DivertEngine
        s.moves, s.share, s.window = moves, share, (start_interval, end)
        out[name] = core.run_variant(s, cfg, setup, routes, D, spec, {"name": name}, seed, None, t_start=start_interval,
                                     t_eval=start_interval, t_end=t_end, keep_edges=True, t_dep_end=end)
    ref, itv = out["reference"], out["intervention"]
    vr, vi = ref["series"]["veh_h"].to_numpy(), itv["series"]["veh_h"].to_numpy()
    k_end = end - start_interval
    d = vi - vr

    def rec(tol):
        within = np.abs(d) <= tol * np.maximum(vr, 1e-9)
        for k in range(k_end, len(d) - 2):
            if within[k:k + 3].all():
                return int((k - k_end) * 5)
        return None
    sec = np.zeros(setup.net.n_edges, bool)
    sec[:] = itv["over_any"] & ~ref["over_any"]
    sec[e] = False
    dtt = (itv["TT"][:k_end] - ref["TT"][:k_end]).mean(axis=0)
    top = np.argsort(-dtt)[:10]
    alt_edges = sorted({int(x) for _, a in moves for x in routes.paths.path_edges[a]} - {e})
    return {
        "source_road_id": source_road_id, "diversion_pct": diversion_pct, "seed": seed, "start_interval": start_interval,
        "duration_intervals": duration_intervals, "capacity_multiplier": capacity_multiplier, "n_od_moves": len(moves),
        "moved_trips": float((ref["PT"][:k_end] - itv["PT"][:k_end]).clip(min=0).sum()) if moves else 0.0,
        "delta_TSTT_veh_h": float(itv["row"]["TSTT_veh_h"] - ref["row"]["TSTT_veh_h"]),
        "delta_TSTT_measurement_veh_h": float(d[:k_end].sum()), "delta_TSTT_recovery_veh_h": float(d[k_end:].sum()),
        "reference_TSTT_veh_h": float(ref["row"]["TSTT_veh_h"]),
        "delta_mean_tt_min": float(itv["row"]["mean_tt_min"] - ref["row"]["mean_tt_min"]),
        "delta_unfinished_trips": float(itv["row"]["unfinished_trips"] - ref["row"]["unfinished_trips"]),
        "source_delta_tt_s": float(dtt[e]),
        "alternative_delta_tt_s_mean": float(dtt[alt_edges].mean()) if alt_edges else None,
        "secondary_congestion_edges": [str(setup.net.road_id[i]) for i in np.nonzero(sec)[0]],
        "n_secondary_congestion_edges": int(sec.sum()),
        "top_delta_tt_edges": [{"road_id": str(setup.net.road_id[i]), "delta_tt_s": round(float(dtt[i]), 1)} for i in top if dtt[i] > 0.5],
        "recovery_minutes_1pct": rec(0.01), "recovery_minutes_5pct": rec(0.05),
        "max_conservation_residual": max(ref["row"]["max_conservation_residual"], itv["row"]["max_conservation_residual"]),
        "runtime_s": round(time.time() - t0, 1), "result_type": "simulation (synthetic V2.1, fluid queue model)",
    }


def run_pairs(seeds: list[int]) -> None:
    nip = pd.read_parquet(core.DATASETS / "scenarios" / "network_impact_pairs.parquet")
    div = pd.read_parquet(core.DATASETS / "scenarios" / "diversion_scenarios.parquet").set_index("diversion_id")
    out = core.RESULTS / "network_impact_pairs_results.csv"
    rows = pd.read_csv(out).to_dict("records") if out.exists() else []
    done = {(x["pair_id"], int(x["seed"])) for x in rows}
    for seed in seeds:
        for r in nip.itertuples(index=False):
            if (r.pair_id, seed) in done:
                continue
            d = div.loc[r.diversion_id]
            cap = float(d["incident_capacity_multiplier"]) or 0.3  # closure contexts run as x0.3 (see report)
            h, m = map(int, str(d["start_time"]).split(":"))
            res = assess_diversion(d["source_road"], float(d["diversion_proportion_pct"]), (h * 60 + m) // 5, int(d["duration_minutes"]) // 5,
                                   seed, cap, 36, str(d["alternative_route_ids"]).split(";"))
            rows.append({"pair_id": r.pair_id, "diversion_id": r.diversion_id, "incident_context": d["incident_context"],
                         **{k: v for k, v in res.items() if k not in ("secondary_congestion_edges", "top_delta_tt_edges")}})
            print(time.strftime("%H:%M:%S"), r.pair_id, seed, round(res["delta_TSTT_veh_h"], 2), res["runtime_s"], flush=True)
            pd.DataFrame(rows).to_csv(out, index=False)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", action="store_true")
    ap.add_argument("--seeds", default="42")
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()
    if a.pairs:
        run_pairs([int(s) for s in a.seeds.split(",")])
    if a.demo:
        t = time.time()
        r = assess_diversion("5612405821_6897347988_0", 30, 96, 24, 42)
        print(json.dumps({k: v for k, v in r.items() if k != "secondary_congestion_edges"}, indent=1), "\ncold call", round(time.time() - t, 1), "s")
        t = time.time()
        r = assess_diversion("5612405821_6897347988_0", 50, 96, 24, 42)
        print("warm call (snapshot cached)", round(time.time() - t, 1), "s")
