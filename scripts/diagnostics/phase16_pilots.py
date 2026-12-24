"""Phase 1.6 offline feasibility pilots (small, measured; not production experiments).

network-impact  Controlled diversion pairs: a capacity incident (x0.3, 08:00-10:00) on a source road; reference = no diversion,
                intervention = a share of the affected OD paths moved to a connected alternative candidate path. Identical seed,
                demand (Poisson draws happen before the route split), incidents and initial state. One weekday, controlled mode.
                -> datasets/scenarios/pilots/network_impact_pilot_results.parquet (result schema of section 16)
                   datasets/scenarios/pilots/network_impact_pilot_summary.json
emergency-probe Passive travel-time probe on the stored V2.1 traffic state (test period): normal route (static free-flow
                shortest) vs emergency-aware route (fastest on the travel times observed at request time), both traversed
                with the time-dependent edge travel times; plus a hypothetical signal-priority bound (signal delay removed on
                the route's controlled approaches, ignoring effects on other traffic). A passive probe does not evaluate an
                active priority policy.
                -> datasets/scenarios/pilots/emergency_probe_pilot.parquet, emergency_probe_pilot_summary.json

Usage: python scripts/diagnostics/phase16_pilots.py --pilot network-impact|emergency-probe [--workers 3]
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, dataset_dirs, get_logger, load_config, write_json  # noqa: E402

LOG = get_logger("phase16_pilots")
SCN, DER = DATASETS / "scenarios", DATASETS / "derived"
OUT = SCN / "pilots"
INC_START, INC_END, REC_END = 96, 120, 156  # 08:00, 10:00, 13:00 (5-min intervals)


def diversion_engine(base_cls, moves: list[tuple[np.ndarray, int]], share: float, t_window: tuple[int, int]):
    """Engine whose route split moves ``share`` of the trips on the given paths to one alternative path."""
    class Diverting(base_cls):
        t_int = 0

        def split_demand(self, od_trips, edge_tt, closed):
            pt = super().split_demand(od_trips, edge_tt, closed)
            if share > 0 and t_window[0] <= self.t_int < t_window[1]:
                for src_paths, alt in moves:
                    moved = pt[src_paths] * share
                    pt[src_paths] -= moved
                    pt[alt] += moved.sum()
            self.t_int += 1
            return pt
    return Diverting


def run_pair(args: tuple) -> dict:
    from scripts.diagnostics.sim_harness import Setup, simulate
    from scripts.generation.queue_model_v2 import QueueModelV2
    pair_id, version, src_edge, moves, share, cap_mult, seed = args
    cfg = load_config(version=version)
    setup = Setup(cfg, seed)
    cls = diversion_engine(QueueModelV2, [(np.asarray(a, int), int(b)) for a, b in moves], share, (INC_START, INC_END))
    res = simulate(cfg, cls, setup, days=1, seed=seed, controlled=True, demand_mult=1.0,
                   forced_capacity=[(src_edge, INC_START, INC_END, cap_mult)], collect_edges=np.arange(setup.net.n_edges))
    c = res["collected"]
    return {"pair_id": pair_id, "share": share, "summary": res["summary"], "ts": res["timeseries"],
            "tt": c["tt"], "out": c["outflow"], "occ": c["occupancy"], "queue": c["queue"], "timestamps": c["timestamps"]}


def network_impact(version: str, workers: int, n_roads: int) -> None:
    from scripts.diagnostics.sim_harness import Setup
    cfg = load_config(version=version)
    setup = Setup(cfg, 42)
    net, paths = setup.net, setup.paths
    rid = np.asarray(net.road_id, str)
    idx = {r: i for i, r in enumerate(rid)}
    key = {tuple(int(e) for e in pe): p for p, pe in enumerate(paths.path_edges)}
    div = pd.read_parquet(SCN / "diversion_scenarios.parquet")
    alt = pd.read_parquet(DER / "alternative_paths.parquet").set_index("route_id")
    roads = div["source_road"].drop_duplicates().head(n_roads).tolist()
    jobs, meta = [], []
    for road in roads:
        d = div[div["source_road"] == road]
        e = idx[road]
        moves = []
        for od_route in d.iloc[0]["alternative_route_ids"].split(";"):
            a = alt.loc[od_route]
            if a["route_source"] != "existing_candidate_path":
                continue
            pa = key.get(tuple(idx[x] for x in a["ordered_edge_ids"].split(";")))
            if pa is None:
                continue
            od = paths.path_od[pa]
            src = [p for p in np.where(paths.path_od == od)[0] if e in set(paths.path_edges[p].tolist())]
            if src:
                moves.append((src, int(pa)))
        if not moves:
            continue
        cap = float(d.iloc[0]["incident_capacity_multiplier"]) or 0.3
        for pct in (0, 30, 100):
            row = d[d["diversion_proportion_pct"] == pct].iloc[0]
            jobs.append((row["diversion_id"], version, e, [(list(map(int, s)), a) for s, a in moves], pct / 100, cap, 42))
            meta.append({"diversion_id": row["diversion_id"], "source_road": road, "pct": pct, "n_moves": len(moves)})
    LOG.info("network impact pilot: %d runs (%d roads)", len(jobs), len(roads))
    with ProcessPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(run_pair, jobs))
    by = {r["pair_id"]: r for r in res}
    nip = pd.read_parquet(SCN / "network_impact_pairs.parquet") if (SCN / "network_impact_pairs.parquet").exists() else None
    # hop distance from the source road (directed, both ways)
    g = nx.DiGraph()
    mv = pd.read_parquet(DER / "intersection_movements.parquet")
    g.add_edges_from((idx[a], idx[b]) for a, b in zip(mv["from_road_id"], mv["to_road_id"]))
    rows, summ = [], []
    for road in roads:
        m = [x for x in meta if x["source_road"] == road]
        if not m:
            continue
        ref = by[[x for x in m if x["pct"] == 0][0]["diversion_id"]]
        e = idx[road]
        hop = {**{k: v for k, v in nx.single_source_shortest_path_length(g.reverse(copy=False), e, cutoff=6).items()},
               **nx.single_source_shortest_path_length(g, e, cutoff=6)}
        alt_edges = set()
        for s, a in jobs[[j[0] for j in jobs].index([x for x in m if x["pct"] == 100][0]["diversion_id"])][3]:
            alt_edges |= set(paths.path_edges[a].tolist())
        for x in m:
            if x["pct"] == 0:
                continue
            iv = by[x["diversion_id"]]
            win = slice(INC_START, REC_END)
            sp_b = net.length_m / ref["tt"][win] * 3.6
            sp_i = net.length_m / iv["tt"][win] * 3.6
            ts = ref["timestamps"][win]
            pair = None
            if nip is not None:
                pr = nip[nip["diversion_id"] == x["diversion_id"]]
                pair = pr["pair_id"].iloc[0] if len(pr) else None
            for j in range(net.n_edges):
                h = hop.get(j)
                itype = "direct_source" if j == e else ("direct_alternative" if j in alt_edges else ("indirect" if h is not None and h <= 3 else "network"))
                for k in range(len(ts)):
                    rows.append((pair, x["diversion_id"], rid[j], ts[k], sp_b[k, j], sp_i[k, j], ref["tt"][win][k, j], iv["tt"][win][k, j],
                                 ref["queue"][win][k, j], iv["queue"][win][k, j], itype, h))
            # network-wide (whole day and windows); TSTT includes vehicle-hours waiting at origins
            def tstt(r, sl):
                t = r["ts"].iloc[sl]
                return float(t["vht"].sum() + t["origin_waiting_veh_h"].sum())
            d_int = (iv["ts"]["vht"] + iv["ts"]["origin_waiting_veh_h"]) - (ref["ts"]["vht"] + ref["ts"]["origin_waiting_veh_h"])
            base_int = ref["ts"]["vht"] + ref["ts"]["origin_waiting_veh_h"]
            within = (d_int.abs() <= 0.01 * base_int.clip(lower=1e-9)).to_numpy()
            rec = next((k for k in range(INC_END, len(within) - 2) if within[k:k + 3].all()), None)
            ff = net.length_m / np.maximum(ref["tt"], 1e-9) * 3.6 / net.ffs_kph
            ffi = net.length_m / np.maximum(iv["tt"], 1e-9) * 3.6 / net.ffs_kph
            summ.append({"pair_id": pair, "diversion_id": x["diversion_id"], "source_road": road, "diversion_pct": x["pct"], "od_moves": x["n_moves"],
                         "delta_TSTT_veh_h_day": tstt(iv, slice(None)) - tstt(ref, slice(None)),
                         "delta_TSTT_veh_h_08_13": tstt(iv, slice(INC_START, REC_END)) - tstt(ref, slice(INC_START, REC_END)),
                         "baseline_TSTT_veh_h_08_13": tstt(ref, slice(INC_START, REC_END)),
                         "delta_origin_wait_veh_h_day": float(iv["ts"]["origin_waiting_veh_h"].sum() - ref["ts"]["origin_waiting_veh_h"].sum()),
                         "delta_completed_trips_day": float(iv["summary"]["completed_trips"] - ref["summary"]["completed_trips"]),
                         "delta_unfinished_trips_end": float(iv["summary"]["unfinished_trips"] - ref["summary"]["unfinished_trips"]),
                         "delta_total_queue_veh_h_day": float(iv["summary"]["total_queue_veh_h"] - ref["summary"]["total_queue_veh_h"]),
                         "delta_congested_road_intervals_08_13": int((ffi[INC_START:REC_END] < 0.3).sum() - (ff[INC_START:REC_END] < 0.3).sum()),
                         "source_road_delta_tt_s_08_10_mean": float((iv["tt"][INC_START:INC_END, e] - ref["tt"][INC_START:INC_END, e]).mean()),
                         "alternative_edges_delta_tt_s_08_10_mean": float(np.mean([(iv["tt"][INC_START:INC_END, j] - ref["tt"][INC_START:INC_END, j]).mean() for j in alt_edges - {e}])) if alt_edges - {e} else None,
                         "recovery_interval_after_10_00": None if rec is None else str(ref["ts"]["timestamp"].iloc[rec]),
                         "recovery_minutes_after_incident_end": None if rec is None else (rec - INC_END) * 5,
                         "conservation_residual_max": max(iv["summary"]["max_abs_conservation_residual"], ref["summary"]["max_abs_conservation_residual"])})
    cols = ["pair_id", "diversion_id", "road_id", "timestamp", "baseline_speed", "intervention_speed", "baseline_travel_time", "intervention_travel_time",
            "baseline_queue", "intervention_queue", "impact_type", "hop_distance"]
    df = pd.DataFrame(rows, columns=cols)
    df["delta_speed"] = df["intervention_speed"] - df["baseline_speed"]
    df["delta_travel_time"] = df["intervention_travel_time"] - df["baseline_travel_time"]
    df["delta_queue"] = df["intervention_queue"] - df["baseline_queue"]
    df["scenario_id"], df["strategy_id"] = "S11", "pilot_fixed_share_diversion"
    s = pd.DataFrame(summ).set_index("diversion_id")["recovery_minutes_after_incident_end"]
    df["recovery_time"] = df["diversion_id"].map(s)
    df["result_type"] = "measured_offline_pilot"
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(OUT / "network_impact_pilot_results.parquet", index=False)
    write_json(OUT / "network_impact_pilot_summary.json", {
        "version": version, "design": "1 weekday (2026-09-01), controlled mode (no random incidents, rain or events), seed 42, incident x0.3 capacity 08:00-10:00 "
                                       "on the source road, diversion applied 08:00-10:00, measurement 08:00-10:00, recovery 10:00-13:00",
        "delta_definitions": {"delta_travel_time": "intervention_travel_time - baseline_travel_time (per road, interval)",
                              "delta_TSTT": "intervention TSTT - baseline TSTT; TSTT = vehicle-hours on edges + vehicle-hours waiting at origins"},
        "pairs": summ, "result_type": "measured_offline_pilot (not a production strategy evaluation)"})
    LOG.info("pilot summary: %s", [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in x.items() if k in ("source_road", "diversion_pct", "delta_TSTT_veh_h_day", "recovery_minutes_after_incident_end")} for x in summ])


def emergency_probe(version: str) -> None:
    from scripts.generation.network_model import load_sim_network
    from scripts.generation.queue_model_v2 import junction_attributes
    cfg = load_config(version=version)
    net = load_sim_network(cfg)
    att = junction_attributes(net, cfg)
    rid = np.asarray(net.road_id, str)
    idx = {r: i for i, r in enumerate(rid)}
    syn = dataset_dirs(version)["synthetic"]
    pairs = pd.read_parquet(SCN / "emergency_priority_pairs.parquet")
    req = pd.read_parquet(DATASETS / "supplementary" / "emergency_requests.parquet").set_index("request_id")
    use = pairs[pairs["comparison_mode"] == "emergency_aware_routing"]
    start = use["request_timestamp"].min().floor("D")
    tab = pq.read_table(syn / "historical_traffic.parquet", columns=["timestamp", "road_id", "true_travel_time_sec", "signal_delay_sec", "road_closed", "travel_time_sec"],
                        filters=[("timestamp", ">=", start)]).to_pandas()
    tab["e"] = tab["road_id"].map(idx)
    times = np.sort(tab["timestamp"].unique())
    T = {t: i for i, t in enumerate(pd.DatetimeIndex(times))}
    n_t = len(times)
    TT = np.full((n_t, net.n_edges), np.nan)
    SD = np.zeros((n_t, net.n_edges))
    CL = np.zeros((n_t, net.n_edges), bool)
    OBS = np.full((n_t, net.n_edges), np.nan)
    ti = tab["timestamp"].map(T).to_numpy()
    TT[ti, tab["e"].to_numpy()] = tab["true_travel_time_sec"].to_numpy(float)
    SD[ti, tab["e"].to_numpy()] = tab["signal_delay_sec"].fillna(0).to_numpy(float)
    CL[ti, tab["e"].to_numpy()] = tab["road_closed"].fillna(False).to_numpy(bool)
    OBS[ti, tab["e"].to_numpy()] = tab["travel_time_sec"].to_numpy(float)
    ctrl = att["phases"].to_numpy() > 0
    t0_ts = pd.DatetimeIndex(times)[0]

    def traverse(path: list[int], t_start: pd.Timestamp, priority: bool) -> tuple[float | None, str]:
        t = 0.0
        for e in path:
            k = int(((t_start - t0_ts).total_seconds() + t) // 300)
            if k >= n_t:
                return None, "beyond_dataset_end"
            if CL[k, e]:
                return None, "blocked_by_closure"
            tt = TT[k, e]
            if priority and ctrl[e]:
                tt = max(net.tff_s[e], tt - SD[k, e])
            t += tt
        return t, "completed"

    def graph(weights: np.ndarray, closed: set[int]) -> nx.DiGraph:
        g = nx.DiGraph()
        for i, (u, v) in enumerate(zip(net.source, net.target)):
            if i in closed or not np.isfinite(weights[i]):
                continue
            u, v = int(u), int(v)
            if not g.has_edge(u, v) or g[u][v]["w"] > weights[i]:
                g.add_edge(u, v, w=float(weights[i]), idx=i)
        return g

    def sp(g, a, b):
        try:
            nodes = nx.dijkstra_path(g, a, b, weight="w")
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None
        return [g[x][y]["idx"] for x, y in zip(nodes[:-1], nodes[1:])]

    rows = []
    for r in use.itertuples():
        q = req.loc[r.emergency_request_id]
        ctx = json.loads(q["incident_context"])
        closed = {idx[x] for x in ctx["closed_edges"]}
        k = int((r.request_timestamp - t0_ts).total_seconds() // 300)
        closed_now = closed | set(np.where(CL[k])[0].tolist())
        normal = sp(graph(net.tff_s.astype(float), closed), int(r.origin_node), int(r.destination_node))
        obs = np.where(np.isfinite(OBS[k]), OBS[k], net.tff_s)  # observed travel times at request time (missing -> free flow)
        aware = sp(graph(obs, closed_now), int(r.origin_node), int(r.destination_node))
        ne, ns = traverse(normal, r.request_timestamp, False) if normal else (None, "no_route")
        ae, as_ = traverse(aware, r.request_timestamp, False) if aware else (None, "no_route")
        pe, ps = traverse(aware, r.request_timestamp, True) if aware else (None, "no_route")
        rows.append({"emergency_request_id": r.emergency_request_id, "scenario_id": r.scenario_id, "origin_node": r.origin_node,
                     "destination_node": r.destination_node, "hospital_id": r.hospital_id, "request_timestamp": r.request_timestamp,
                     "traffic_scenario": r.traffic_scenario, "normal_eta": ne, "normal_status": ns,
                     "aware_route_eta": ae, "aware_status": as_, "priority_eta": None,
                     "hypothetical_signal_priority_bound_eta": pe,
                     "response_time_saved_aware_vs_normal": None if ne is None or ae is None else ne - ae,
                     "route_distance": float(net.length_m[aware].sum()) if aware else None,
                     "affected_intersections": int(sum(ctrl[e] for e in aware)) if aware else None,
                     "additional_network_delay": None, "additional_queue": None, "recovery_time": None,
                     "unserved_status": "unreachable" if aware is None else ("served" if as_ == "completed" else as_),
                     "probe_type": "passive_travel_time_probe", "note": "scenario closures affect routing only; the stored traffic state did not "
                                                                         "simulate the scenario incident; priority bound ignores impacts on other traffic"})
    df = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(OUT / "emergency_probe_pilot.parquet", index=False)
    ok = df.dropna(subset=["normal_eta", "aware_route_eta"])
    write_json(OUT / "emergency_probe_pilot_summary.json", {
        "version": version, "requests": len(df), "both_completed": len(ok),
        "unserved_status": df["unserved_status"].value_counts().to_dict(),
        "median_normal_eta_s": float(ok["normal_eta"].median()) if len(ok) else None,
        "median_aware_eta_s": float(ok["aware_route_eta"].median()) if len(ok) else None,
        "median_saved_s_aware_vs_normal": float(ok["response_time_saved_aware_vs_normal"].median()) if len(ok) else None,
        "share_aware_faster": float((ok["response_time_saved_aware_vs_normal"] > 1).mean()) if len(ok) else None,
        "median_hypothetical_priority_bound_eta_s": float(df["hypothetical_signal_priority_bound_eta"].median()),
        "interpretation": "Passive probe: travel times of the stored aggregate traffic state, no feedback of the vehicle on traffic. "
                          "The signal-priority figure is an upper bound (signal delay removed), not an evaluated policy.",
        "fields_left_empty": ["priority_eta", "additional_network_delay", "additional_queue", "recovery_time"]})
    LOG.info("emergency probe: %d requests, %s", len(df), df["unserved_status"].value_counts().to_dict())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pilot", required=True, choices=["network-impact", "emergency-probe"])
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"])
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--roads", type=int, default=3)
    a = p.parse_args()
    if a.pilot == "network-impact":
        network_impact(a.version, a.workers, a.roads)
    else:
        emergency_probe(a.version)


if __name__ == "__main__":
    main()
