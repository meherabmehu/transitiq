"""Emergency strategies E1 / E2 / E3 in the ACTIVE engine (simulation only; no real signal control is implied).

Protocol (see docs/emergency_intelligence_report.md):
* One controlled weekday base trajectory (V2.1 demand draws, seed 42) is simulated once; every request is mapped to its
  time of day on that day (the request's calendar day / weekday is not reproduced - disclosed limitation).
* For each request a branch starts 30 min before the request time from the base trajectory, with the request's traffic
  context active for the whole branch (closed edges, capacity-reduced edges, heavy rain) and lasts 90 min:
  - reference branch (no priority): carries the passive probes E1 and E2,
  - priority branch: identical, plus simulated signal priority for the E3 probe.
* Probe: traverses its route edge by edge; entering an edge during interval k it needs the travel time the engine
  produced for edge and interval k. Closed edges block it; a single vehicle does not change the fluid traffic.
* E1 = normal routing, strategy B cost: among the 4 free-flow Yen candidate routes (legal movements, open at request),
  the one with the lowest current (lagged) travel time; fixed after departure.
* E2 = emergency-aware routing: fastest path on the current travel times over the vehicle's access profile
  (emergency_vehicle_profiles.json), closed edges excluded, re-planned at every 5-min boundary.
* E3 = E2 routing on the priority branch + simulated priority: before each interval the probe's stop-line arrival at each
  controlled approach of its planned route is predicted from the latest travel times; if it falls inside the interval
  (or the next one) the approach gets a green window [t - 20 s, t + 40 s] (60 s, SP14) and the other approaches of the same
  junction cluster are held red for that window; one active window per cluster (first come). The fixed-time plan resumes
  unchanged afterwards (recovery = queue dissipation, measured). On a prioritised approach the probe needs its running time
  plus the time to discharge the queue ahead at saturation flow, if its actual stop-line time falls in the window;
  otherwise the engine travel time.
Priority is applied through properties ``green_s`` / ``green_start`` that the engine reads every substep.

Usage: python experiments/phase2b/emergency.py [--limit N] [--s18 10]
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from itertools import islice
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

BRANCH_BEFORE, BRANCH_LEN = 6, 18
WIN_PRE, WIN_POST = 20.0, 40.0
# bounded priority policies (hardening): window [t - pre, t + post]; at most max_per_cluster windows per junction cluster per
# request; qguard: no window if a conflicting approach of the cluster holds more than qguard vehicles (mean queue of the
# latest interval). "prio" is the E3 policy of the main evaluation.
POLICIES = {"prio": {"pre": 20.0, "post": 40.0, "max_per_cluster": None, "qguard": None},
            "prio_g30": {"pre": 10.0, "post": 20.0, "max_per_cluster": None, "qguard": None},
            "prio_one": {"pre": 20.0, "post": 40.0, "max_per_cluster": 1, "qguard": None},
            "prio_qguard": {"pre": 20.0, "post": 40.0, "max_per_cluster": None, "qguard": 20.0}}


def e3key(branch: str) -> str:
    return "E3" if branch == "prio" else "E3_" + branch[len("prio_"):]


class PriorityEngine(core.StrategyEngine):
    """StrategyEngine with time-limited green overrides (simulated signal priority)."""

    def _prio_arrays(self):
        gs, st = self.__dict__["_gs"], self.__dict__["_gst"]
        wins = self.__dict__.get("prio", [])
        if not wins:
            return gs, st
        t = self.t_sim
        act = [w for w in wins if w[2] <= t < w[3]]
        if not act:
            return gs, st
        gs, st = gs.copy(), st.copy()
        for e, confl, a, b in act:
            gs[e], st[e] = self.cycle, 0.0     # green for the whole cycle while active
            gs[confl] = 0.0                    # conflicting approaches red
        self.__dict__["prio_active_substeps"] = self.__dict__.get("prio_active_substeps", 0) + 1
        return gs, st

    @property
    def green_s(self):
        return self._prio_arrays()[0]

    @green_s.setter
    def green_s(self, v):
        self.__dict__["_gs"] = v

    @property
    def green_start(self):
        return self._prio_arrays()[1]

    @green_start.setter
    def green_start(self, v):
        self.__dict__["_gst"] = v


def to_priority(m: core.StrategyEngine) -> PriorityEngine:
    m.__dict__["_gs"] = m.__dict__.pop("green_s")
    m.__dict__["_gst"] = m.__dict__.pop("green_start")
    m.__class__ = PriorityEngine
    m.__dict__["prio"] = []
    return m


def graph(net, w: np.ndarray, allowed: np.ndarray) -> nx.DiGraph:
    g = nx.DiGraph()
    for i, (u, v) in enumerate(zip(net.source, net.target)):
        if not allowed[i] or not np.isfinite(w[i]):
            continue
        u, v = int(u), int(v)
        if not g.has_edge(u, v) or g[u][v]["w"] > w[i]:
            g.add_edge(u, v, w=float(w[i]), idx=i)
    return g


def sp(g, a, b):
    try:
        n = nx.dijkstra_path(g, a, b, weight="w")
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None
    return [g[x][y]["idx"] for x, y in zip(n[:-1], n[1:])]


class Probe:
    def __init__(self, route, t0, dest, replan):
        self.route, self.pos, self.clock, self.dest, self.replan = list(route or []), 0, float(t0), dest, replan
        self.t0, self.status, self.edges, self.prio_hits, self.prio_windows = float(t0), "en_route" if route else "unreachable", [], 0, 0

    def done(self):
        return self.status != "en_route"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--s18", type=int, default=10)
    ap.add_argument("--policies", default="prio")
    ap.add_argument("--out", default=str(core.RESULTS / "emergency_results.csv"))
    a = ap.parse_args()
    PRIO = a.policies.split(",")
    out_csv = Path(a.out)
    t_all = time.time()
    cfg, setup, R = core.load_world()
    net = setup.net
    N = net.n_edges
    rid = {r: i for i, r in enumerate(np.asarray(net.road_id, str))}
    prof = {p["vehicle_class"]: p for p in json.loads((core.DATASETS / "supplementary" / "emergency_vehicle_profiles.json").read_text(encoding="utf-8"))["profiles"]}
    req = pd.read_parquet(core.DATASETS / "supplementary" / "emergency_requests.parquet").set_index("request_id")
    pairs = pd.read_parquet(core.DATASETS / "scenarios" / "emergency_priority_pairs.parquet")
    ids = list(dict.fromkeys(pairs["emergency_request_id"]))
    s18 = req[(req["scenario_id"] == "S18")].sort_values("request_timestamp")
    s18 = s18[s18["network_reachability"] != "unreachable"]
    ids += list(s18.index[:a.s18])
    if a.limit:
        ids = ids[:a.limit]
    hc = net.edges["highway_class"].astype(str).str.replace("_link", "", regex=False).to_numpy()
    access = {"ambulance": np.ones(N, bool), "rescue_vehicle": np.ones(N, bool),
              "fire_service": np.isin(hc, ["trunk", "primary", "secondary", "tertiary"])}
    mv = pd.read_parquet(core.DATASETS / "derived" / "intersection_movements.parquet")
    bad = {(rid[x], rid[y]) for x, y, ok in zip(mv["from_road_id"], mv["to_road_id"], mv["is_valid_movement"]) if not ok}
    D = core.demand_draws(cfg, setup, 42, 1.0, t_end=core.IPD)
    rc_h, rs_h = float(cfg["weather"]["heavy_rain"]["capacity_multiplier"]), float(cfg["weather"]["heavy_rain"]["speed_multiplier"])

    jobs = []
    for q in ids:
        r = req.loc[q]
        ts = r["request_timestamp"]
        sec = ts.hour * 3600 + ts.minute * 60 + ts.second
        jobs.append((max(0, int(sec // 300) - BRANCH_BEFORE), sec, q, r))
    jobs.sort(key=lambda x: x[0])
    base = core.make_engine(cfg, setup, R)
    base.configure(R, None, None, 42)
    t_cur = 0
    att = base.attributes
    cluster = att["cluster_id"].to_numpy()
    ctrl = base.is_ctrl
    rows, series = [], []
    for tb, sec, q, r in jobs:
        while t_cur < tb:
            pt = base.split_demand(D[t_cur], base.last_tt, np.zeros(N, bool))
            base.run_interval(pt, np.ones(N), np.ones(N), np.zeros(N, bool))
            t_cur += 1
        ctx = json.loads(r["incident_context"])
        closed_e = np.zeros(N, bool)
        for x in ctx.get("closed_edges") or []:
            if x in rid:
                closed_e[rid[x]] = True
        capm = np.ones(N)
        for x in ctx.get("capacity_reduced_edges") or []:
            if x in rid:
                capm[rid[x]] *= float(ctx.get("capacity_multiplier") or 1.0)
        rain = bool(ctx.get("rain"))
        capm_all = capm * (rc_h if rain else 1.0)
        spd = np.full(N, rs_h if rain else 1.0)
        vclass = r["vehicle_type"]
        acc = access.get(vclass, np.ones(N, bool))
        o, dnode = int(r["origin_node"]), int(r["destination_node"])
        t_end_s = (tb + BRANCH_LEN) * 300.0
        res = {"request_id": q, "scenario_id": r["scenario_id"], "traffic_scenario": r["traffic_scenario"], "vehicle_type": vclass,
               "request_time": str(ts), "dataset_reachability": r["network_reachability"]}
        g_static = graph(net, np.where(closed_e, np.inf, net.tff_s), acc)
        if sp(g_static, o, dnode) is None:
            for pname in ["E1", "E2"] + [e3key(b) for b in PRIO]:
                res[f"{pname}_status"], res[f"{pname}_time_s"] = "unreachable", None
            rows.append(res)
            print(time.strftime("%H:%M:%S"), q, "unreachable (no route under the request closures / access profile)", flush=True)
            continue
        branches = {}
        for name in ["ref"] + PRIO:
            m = copy.deepcopy(base)
            m.configure(R, None, None, 42)
            if name != "ref":
                to_priority(m)
            branches[name] = m
        # E1 candidate routes (free-flow Yen, legal, open)
        cands = []
        if o in net.graph and dnode in net.graph:
            try:
                for nodes in islice(nx.shortest_simple_paths(net.graph, o, dnode, weight="tff"), 15):
                    e = [net.uv_to_edge[(x, y)] for x, y in zip(nodes[:-1], nodes[1:])]
                    if any((x, y) in bad for x, y in zip(e[:-1], e[1:])) or closed_e[e].any() or not acc[e].all():
                        continue
                    cands.append(e)
                    if len(cands) >= 4:
                        break
            except nx.NetworkXNoPath:
                pass
        probes = {"E1": None, "E2": None, **{e3key(b): None for b in PRIO}}
        VH = {n_: [] for n_ in branches}
        Q = {n_: [] for n_ in branches}
        affected = {b: set() for b in PRIO}
        for k in range(BRANCH_LEN):
            t = tb + k
            t_s, t_e = t * 300.0, (t + 1) * 300.0
            for name, m in branches.items():
                lt = np.where(closed_e, np.inf, m.last_tt)
                # departures happen at the request time (inside interval sec // 300)
                if t_s <= sec < t_e:
                    if name == "ref":
                        if cands:
                            c = [float(lt[e].sum()) for e in cands]
                            probes["E1"] = Probe(cands[int(np.argmin(c))], sec, dnode, False)
                        else:
                            probes["E1"] = Probe(None, sec, dnode, False)
                        probes["E2"] = Probe(sp(graph(net, lt, acc), o, dnode), sec, dnode, True)
                    else:
                        probes[e3key(name)] = Probe(sp(graph(net, lt, acc), o, dnode), sec, dnode, True)
                # E3: plan priority windows for the next ~2 intervals from the latest travel times
                if name != "ref" and probes[e3key(name)] is not None and not probes[e3key(name)].done() and prof.get(vclass, {}).get("signal_priority_eligibility", False):
                    p = probes[e3key(name)]
                    pol = POLICIES[name]
                    pre, post = pol["pre"], pol["post"]
                    clk = p.clock
                    for e in p.route[p.pos:]:
                        if clk > t_e + 300:
                            break
                        run_e = float(m.__dict__.get("_last_run", m.last_tt)[e])
                        clear_e = float(m.__dict__.get("_last_q", np.zeros(N))[e]) / max(m.rate[e] / 3600.0, 1e-6)
                        if ctrl[e]:
                            sl = clk + run_e + clear_e
                            if t_s <= sl < t_e + 300 and not any(w[0] == e for w in m.prio):
                                confl = np.nonzero(ctrl & (cluster == cluster[e]) & (np.arange(N) != e))[0]
                                clash = any(cluster[w[0]] == cluster[e] and w[2] < sl + post and sl - pre < w[3] for w in m.prio)
                                n_cl = sum(cluster[w[0]] == cluster[e] for w in m.prio)
                                if pol["max_per_cluster"] is not None and n_cl >= pol["max_per_cluster"]:
                                    clash = True
                                lq = m.__dict__.get("_last_q", np.zeros(N))
                                if pol["qguard"] is not None and len(confl) and float(lq[confl].max()) > pol["qguard"]:
                                    clash = True
                                    p.__dict__["guard_skips"] = p.__dict__.get("guard_skips", 0) + 1
                                if not clash:
                                    m.prio.append((e, confl, sl - pre, sl + post))
                                    p.prio_windows += 1
                                    affected[name].add(int(cluster[e]))
                        clk += (run_e + clear_e) if any(w[0] == e for w in m.prio) else float(m.last_tt[e])
                closed_now = closed_e.copy()
                pt = m.split_demand(D[t], m.last_tt, closed_now)
                st = m.run_interval(pt, capm_all, spd, closed_now)
                m.__dict__["_last_run"], m.__dict__["_last_q"] = st.running_time_s, st.mean_queue
                VH[name].append(st.mean_occupancy.sum() * 300 / 3600 + st.counters["waiting_at_origin"] * 300 / 3600)
                Q[name].append(st.mean_queue.copy())
                tt_k = st.travel_time_s
                # advance probes of this branch through interval k
                for pname in (("E1", "E2") if name == "ref" else (e3key(name),)):
                    p = probes[pname]
                    if p is None or p.done():
                        continue
                    if p.replan and p.pos < len(p.route) and p.clock >= t_s:
                        node = int(net.source[p.route[p.pos]])
                        nr = sp(graph(net, np.where(closed_e, np.inf, m.last_tt if k == 0 else Q_tt[name]), acc), node, dnode)
                        if nr:
                            p.route = p.route[:p.pos] + nr
                    while p.pos < len(p.route) and p.clock < t_e:
                        e = p.route[p.pos]
                        if closed_e[e]:
                            p.status = "blocked_by_closure"
                            break
                        tt = float(tt_k[e])
                        if pname.startswith("E3") and ctrl[e]:
                            for w in m.prio:
                                if w[0] == e:
                                    run = float(st.running_time_s[e])
                                    clear = float(st.mean_queue[e]) / max(m.rate[e] / 3600.0, 1e-6)
                                    sl = p.clock + run + clear
                                    if w[2] <= sl <= w[3]:
                                        tt = min(tt, run + clear)
                                        p.prio_hits += 1
                                    break
                        p.clock += tt
                        p.edges.append(e)
                        p.pos += 1
                    if p.pos >= len(p.route) and p.status == "en_route":
                        p.status = "arrived"
                    elif p.clock >= t_end_s and p.status == "en_route":
                        p.status = "not_arrived_in_branch"
            Q_tt = {n_: branches[n_].last_tt for n_ in branches}
        vr = np.array(VH["ref"])
        k_req = int(sec // 300) - tb
        for pname, p in probes.items():
            ok = p is not None and p.status == "arrived"
            res[f"{pname}_status"] = "unreachable" if p is None else p.status
            res[f"{pname}_time_s"] = (p.clock - p.t0) if ok else None
            res[f"{pname}_distance_m"] = float(net.length_m[p.edges].sum()) if ok else None
            res[f"{pname}_controlled_approaches"] = int(ctrl[p.edges].sum()) if ok else None
        res["ref_TSTT_veh_h"] = float(vr[k_req:].sum())
        for b in PRIO:
            key, sfx = e3key(b), ("" if b == "prio" else "_" + b[len("prio_"):])
            vp = np.array(VH[b])
            p3 = probes[key]
            res[f"{key}_priority_windows"] = p3.prio_windows if p3 else 0
            res[f"{key}_priority_hits"] = p3.prio_hits if p3 else 0
            res[f"{key}_guard_skips"] = p3.__dict__.get("guard_skips", 0) if p3 else 0
            res[f"{key}_prio_active_substeps"] = int(branches[b].__dict__.get("prio_active_substeps", 0)) // 2  # property read twice per substep
            res[f"delta_TSTT_other_veh_h{sfx}"] = float((vp - vr)[k_req:].sum())
            if affected[b]:
                mask = ctrl & np.isin(cluster, list(affected[b]))
                dq = np.array(Q[b])[:, mask] - np.array(Q["ref"])[:, mask]
                res[f"max_delta_queue_cluster_veh{sfx}"] = float(dq.max())
                res[f"sum_delta_queue_cluster_veh_h{sfx}"] = float(dq.sum() * 300 / 3600)
            if p3 is not None and p3.status == "arrived":
                k_arr = int(p3.clock // 300) - tb
                d = np.abs(vp - vr)
                rec = next((k for k in range(k_arr, len(d) - 1) if (d[k:k + 2] <= 0.01 * np.maximum(vr[k:k + 2], 1e-9)).all()), None)
                res[f"recovery_min_after_{key}_arrival"] = None if rec is None else (rec - k_arr) * 5
        rows.append(res)
        series.append(pd.DataFrame({"request_id": q, "interval": np.arange(tb, tb + BRANCH_LEN), "veh_h_ref": vr,
                                    **{f"veh_h_{b}": np.array(VH[b]) for b in PRIO}}))
        print(time.strftime("%H:%M:%S"), q, {k: (round(v, 1) if isinstance(v, float) else v) for k, v in res.items() if k.endswith(("_time_s", "_status")) or k.startswith("delta")}, flush=True)
        pd.DataFrame(rows).to_csv(out_csv, index=False)
    pd.concat(series).to_csv(out_csv.with_name(out_csv.stem.replace("_results", "") + "_series.csv"), index=False, float_format="%.3f")
    print("total", round(time.time() - t_all), "s")


if __name__ == "__main__":
    main()
