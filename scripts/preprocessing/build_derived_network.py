"""Phase 1.6 derived road-network datasets (structural, plus traffic statistics from a synthetic dataset version).

Outputs (datasets/derived/):
  road_adjacency.parquet      directed upstream / downstream neighbours through a modelled junction movement
  road_dependencies.parquet   structural (topology), shared-path and historical-correlation dependencies (correlation is not causation)
  road_criticality.parquet    betweenness, demand-weighted usage, closure detour / disconnection, hospital-path usage, bottleneck frequency
  alternative_paths.parquet   candidate paths audited + diverse alternatives (penalty method, detour-bounded), 1-5 per OD
  route_overlap.parquet       pairwise shared-edge and shared-length overlap per OD
  od_connectivity.parquet     zone / emergency-origin -> zone / hospital reachability, alternatives, single-closure sensitivity
  bottlenecks.parquet         per road and junction cluster; period = train_only (ML-safe) | full_period (research only)
  derived_network_summary.json

Traffic statistics come from datasets/synthetic/<version> (default v2.1, falls back to v2). Training period = split_manifest train.

Usage: python scripts/preprocessing/build_derived_network.py [--version v2.1] [--max-alternatives 5]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, dataset_dirs, get_logger, load_config, read_json, write_json  # noqa: E402
from scripts.generation.network_model import load_sim_network  # noqa: E402
from scripts.generation.queue_model_v2 import junction_attributes  # noqa: E402

LOG = get_logger("derived_network")
DER = DATASETS / "derived"
SUP = DATASETS / "supplementary"
MAX_DETOUR = 1.5        # an alternative must be within 1.5 x the fastest free-flow time of the OD
MAX_JACCARD = 0.8       # and share at most 80 % of its edges with every accepted route
PENALTY = 1.6           # edge-weight multiplier of the penalty method
DEP_HOPS = 3


def build_graph(net) -> nx.DiGraph:
    g = nx.DiGraph()
    for i, (u, v) in enumerate(zip(net.source, net.target)):
        u, v = int(u), int(v)
        if not g.has_edge(u, v) or g[u][v]["tff"] > float(net.tff_s[i]):
            g.add_edge(u, v, tff=float(net.tff_s[i]), length=float(net.length_m[i]), idx=i)
    return g


def path_edges(g: nx.DiGraph, nodes: list[int]) -> list[int]:
    return [g[a][b]["idx"] for a, b in zip(nodes[:-1], nodes[1:])]


def adjacency(net, mv: pd.DataFrame) -> pd.DataFrame:
    down = mv.rename(columns={"from_road_id": "road_id", "to_road_id": "neighbor_road_id"}).assign(
        relationship_type="downstream_movement", is_upstream=False, is_downstream=True, travel_direction="road_id -> neighbor_road_id")
    up = mv.rename(columns={"to_road_id": "road_id", "from_road_id": "neighbor_road_id"}).assign(
        relationship_type="upstream_movement", is_upstream=True, is_downstream=False, travel_direction="neighbor_road_id -> road_id")
    cols = ["road_id", "neighbor_road_id", "via_node", "relationship_type", "travel_direction", "is_upstream", "is_downstream",
            "movement_type", "turn_angle_deg", "is_valid_movement", "restriction_status", "junction_cluster_id"]
    out = pd.concat([down, up], ignore_index=True).rename(columns={"via_node": "connection_node", "restriction_status": "turn_restriction_status"})
    cols = [c if c not in ("via_node", "restriction_status") else {"via_node": "connection_node", "restriction_status": "turn_restriction_status"}[c] for c in cols]
    return out[cols].sort_values(["road_id", "relationship_type", "neighbor_road_id"]).reset_index(drop=True)


def load_traffic(version: str, cols: list[str]) -> tuple[pd.DataFrame, dict]:
    syn = dataset_dirs(version)["synthetic"]
    df = pq.read_table(syn / "historical_traffic.parquet", columns=cols).to_pandas()
    split = read_json(syn / "split_manifest.json")
    return df, split


def ratio_matrix(df: pd.DataFrame, end: pd.Timestamp) -> pd.DataFrame:
    d = df[df["timestamp"] <= end]
    r = (d["true_speed_kph"] / d["free_flow_speed_kph"]).astype(float)
    piv = d.assign(r=r).pivot_table(index="timestamp", columns="road_id", values="r")
    slot = piv.groupby([np.isin(piv.index.dayofweek, (4, 5)), piv.index.hour, piv.index.minute]).transform("mean")
    return piv - slot  # deviation from the (day type, time-of-day) mean -> removes the shared daily cycle


def dependencies(net, g_line: nx.DiGraph, paths: list[list[int]], dev: pd.DataFrame) -> pd.DataFrame:
    rid = np.asarray(net.road_id, str)
    n = len(rid)
    on_path = [set() for _ in range(n)]
    for pi, p in enumerate(paths):
        for e in p:
            on_path[e].add(pi)
    rows = []
    for s in range(n):
        lengths = nx.single_source_shortest_path_length(g_line, s, cutoff=DEP_HOPS)
        for t, hop in lengths.items():
            if t == s:
                continue
            shared = len(on_path[s] & on_path[t]) / len(on_path[s]) if on_path[s] else 0.0
            rows.append({"source_road": rid[s], "affected_road": rid[t], "relationship_type": "downstream_structural", "hop_distance": hop,
                         "shared_path_ratio": round(shared, 4), "dependency_score": round(shared / hop, 4),
                         "estimation_method": "directed_topology + shared candidate paths (structural; not an observed impact)"})
        rev = nx.single_source_shortest_path_length(g_line.reverse(copy=False), s, cutoff=DEP_HOPS)
        for t, hop in rev.items():
            if t == s:
                continue
            shared = len(on_path[s] & on_path[t]) / len(on_path[s]) if on_path[s] else 0.0
            rows.append({"source_road": rid[s], "affected_road": rid[t], "relationship_type": "upstream_structural", "hop_distance": hop,
                         "shared_path_ratio": round(shared, 4), "dependency_score": round(shared / hop, 4),
                         "estimation_method": "directed_topology + shared candidate paths (structural; spillback direction)"})
    dep = pd.DataFrame(rows)
    # historical relationship (training period only): correlation of slot-adjusted speed-ratio deviations, adjacent pairs (1 hop)
    if dev is not None:
        one = dep[(dep["hop_distance"] == 1) & (dep["relationship_type"] == "downstream_structural")]
        corr = []
        for s, t in zip(one["source_road"], one["affected_road"]):
            if s in dev and t in dev:
                a, b = dev[s].to_numpy(), dev[t].to_numpy()
                m = np.isfinite(a) & np.isfinite(b)
                c = float(np.corrcoef(a[m], b[m])[0, 1]) if m.sum() > 100 and a[m].std() > 0 and b[m].std() > 0 else np.nan
            else:
                c = np.nan
            corr.append({"source_road": s, "affected_road": t, "relationship_type": "historical_correlation", "hop_distance": 1,
                         "shared_path_ratio": np.nan, "dependency_score": None if np.isnan(c) else round(c, 4),
                         "estimation_method": "Pearson correlation of slot-adjusted speed-ratio deviations, synthetic training period "
                                              "(association in simulated data; not causal)"})
        dep = pd.concat([dep, pd.DataFrame(corr)], ignore_index=True)
    return dep


def zone_nodes(zones: pd.DataFrame, g: nx.DiGraph) -> dict[str, int]:
    return {z: int(n) for z, n in zip(zones["zone_id"], zones["node_id"]) if int(n) in g}


def alternatives(net, g: nx.DiGraph, cand: pd.DataFrame, zones: pd.DataFrame, prohibited: set, kmax: int) -> pd.DataFrame:
    rid = np.asarray(net.road_id, str)
    idx_of = {r: i for i, r in enumerate(rid)}
    rows = []
    for (o, d), grp in cand.groupby(["origin_zone", "destination_zone"], sort=True):
        routes = [[idx_of[r] for r in s.split(";") if r] for s in grp.sort_values("rank")["road_ids"]]
        srcs = ["existing_candidate_path"] * len(routes)
        best = min(float(net.tff_s[r].sum()) for r in routes) if routes else np.inf
        # Alternatives must connect the same endpoints as the generator's candidate paths. A zone has several loading
        # nodes, and its representative node_id is not necessarily the one its paths start or end at.
        ends = {(int(net.source[r[0]]), int(net.target[r[-1]])) for r in routes if r}
        o_node, d_node = next(iter(ends)) if len(ends) == 1 else (None, None)
        if o_node in g and d_node in g and len(routes) < kmax:
            w = {(a, b): dd["tff"] for a, b, dd in g.edges(data=True)}
            for _ in range(3 * kmax):
                if len(routes) >= kmax:
                    break
                for r in routes:
                    for e in r:
                        key = (int(net.source[e]), int(net.target[e]))
                        w[key] = w[key] * PENALTY if key in w else w.get(key, 1.0)
                try:
                    nodes = nx.dijkstra_path(g, o_node, d_node, weight=lambda a, b, _: w[(a, b)])
                except nx.NetworkXNoPath:
                    break
                cand_e = path_edges(g, nodes)
                tt = float(net.tff_s[cand_e].sum())
                if tt > MAX_DETOUR * best:
                    break
                ce = set(cand_e)
                legal_new = all((rid[a], rid[b]) not in prohibited for a, b in zip(cand_e[:-1], cand_e[1:]))
                if legal_new and all(len(ce & set(r)) / len(ce | set(r)) <= MAX_JACCARD for r in routes):
                    routes.append(cand_e)
                    srcs.append("penalty_method_alternative")
        sets = [set(r) for r in routes]
        for k, (r, src) in enumerate(zip(routes, srcs)):
            jac = [len(sets[k] & s) / len(sets[k] | s) for j, s in enumerate(sets) if j != k]
            legal = all((rid[a], rid[b]) not in prohibited for a, b in zip(r[:-1], r[1:]))
            contiguous = all(int(net.target[a]) == int(net.source[b]) for a, b in zip(r[:-1], r[1:]))
            rows.append({"od_id": f"{o}>{d}", "origin_zone": o, "destination_zone": d, "origin_node": o_node, "destination_node": d_node,
                         "route_id": f"{o}>{d}#{k}", "route_rank": k, "route_source": src, "ordered_edge_ids": ";".join(rid[r]), "n_edges": len(r),
                         "distance_m": round(float(net.length_m[r].sum()), 1), "free_flow_time_sec": round(float(net.tff_s[r].sum()), 1),
                         "detour_ratio": round(float(net.tff_s[r].sum()) / best, 4) if best > 0 else None,
                         "shared_edge_ratio": round(len(sets[k] & sets[0]) / len(sets[k] | sets[0]), 4),
                         "route_diversity": round(1 - float(np.mean(jac)), 4) if jac else None,
                         "restriction_status": "legal_under_mapped_restrictions" if legal else "uses_prohibited_movement",
                         "reachable": bool(contiguous and len(r) > 0), "n_routes_for_od": len(routes)})
    return pd.DataFrame(rows)


def overlap(alt: pd.DataFrame, net) -> pd.DataFrame:
    length = dict(zip(np.asarray(net.road_id, str), net.length_m))
    rows = []
    for od, grp in alt.groupby("od_id"):
        recs = grp.to_dict("records")
        full = [sum(length[e] for e in r["ordered_edge_ids"].split(";")) for r in recs]  # unrounded route lengths
        for i in range(len(recs)):
            for j in range(i + 1, len(recs)):
                a, b = set(recs[i]["ordered_edge_ids"].split(";")), set(recs[j]["ordered_edge_ids"].split(";"))
                sh = sum(length[e] for e in a & b)
                rows.append({"od_id": od, "route_a": recs[i]["route_id"], "route_b": recs[j]["route_id"], "shared_edges": len(a & b),
                             "shared_edge_ratio_jaccard": round(len(a & b) / len(a | b), 4), "shared_length_m": round(float(sh), 1),
                             "shared_length_ratio_min": round(float(sh) / min(full[i], full[j]), 4)})
    return pd.DataFrame(rows)


def closure_analysis(net, g: nx.DiGraph, origins: dict[str, int], dests: dict[str, int]) -> tuple[pd.DataFrame, dict]:
    """Free-flow shortest times between all origins and destinations, normal and with each single edge closed."""
    def times(graph):
        return {o: nx.single_source_dijkstra_path_length(graph, n, weight="tff") for o, n in origins.items()}
    base = times(g)
    base_paths = {o: nx.single_source_dijkstra_path(g, n, weight="tff") for o, n in origins.items()}
    per_edge = []
    worst: dict[tuple[str, str], tuple[float, bool]] = {}
    for e in range(net.n_edges):
        u, v = int(net.source[e]), int(net.target[e])
        if not g.has_edge(u, v) or g[u][v]["idx"] != e:
            per_edge.append({"sim_edge_index": e, "od_pairs_using": 0, "mean_detour_sec": 0.0, "disconnected_pairs": 0})
            continue
        users = [(o, d) for o in origins for d, dn in dests.items() if dn in base_paths[o] and o != d
                 and any(a == u and b == v for a, b in zip(base_paths[o][dn][:-1], base_paths[o][dn][1:]))]
        if not users:
            per_edge.append({"sim_edge_index": e, "od_pairs_using": 0, "mean_detour_sec": 0.0, "disconnected_pairs": 0})
            continue
        data = g[u][v]
        g.remove_edge(u, v)
        detours, disc = [], 0
        for o in sorted({o for o, _ in users}):
            t = nx.single_source_dijkstra_path_length(g, origins[o], weight="tff")
            for oo, d in users:
                if oo != o:
                    continue
                nd = t.get(dests[d])
                if nd is None:
                    disc += 1
                    worst[(o, d)] = (np.inf, True)
                else:
                    det = nd - base[o][dests[d]]
                    detours.append(det)
                    if (o, d) not in worst or (not worst[(o, d)][1] and det > worst[(o, d)][0]):
                        worst[(o, d)] = (det, False)
        g.add_edge(u, v, **data)
        per_edge.append({"sim_edge_index": e, "od_pairs_using": len(users), "mean_detour_sec": round(float(np.mean(detours)), 1) if detours else None,
                         "disconnected_pairs": disc})
    return pd.DataFrame(per_edge), {"base": base, "worst": worst}


def od_connectivity(net, g: nx.DiGraph, zones: pd.DataFrame, alt: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    zn = zone_nodes(zones, g)
    origins = {f"zone:{z}": n for z, n in zn.items()}
    dests = dict(origins)
    if (SUP / "emergency_facilities.parquet").exists():
        ef = pd.read_parquet(SUP / "emergency_facilities.parquet")
        ef = ef[ef["network_accessible"] & ef["facility_type"].isin(["fire_station"])]
        origins.update({f"fire_station:{r.facility_id}": int(r.egress_sim_node) for r in ef.itertuples() if int(r.egress_sim_node) in g})
    if (SUP / "hospitals.parquet").exists():
        h = pd.read_parquet(SUP / "hospitals.parquet")
        h = h[h["network_accessible"]]
        dests.update({f"hospital:{r.hospital_id}": int(r.access_sim_node) for r in h.itertuples() if int(r.access_sim_node) in g})
    per_edge, res = closure_analysis(net, g, origins, dests)
    n_alt = alt.groupby(["origin_zone", "destination_zone"]).size()
    rows = []
    for o, on in origins.items():
        for d, dn in dests.items():
            if o == d or on == dn:
                continue
            t = res["base"][o].get(dn)
            w = res["worst"].get((o, d))
            zo, zd = o.split(":", 1)[1], d.split(":", 1)[1]
            na = int(n_alt.get((zo, zd), 0)) if o.startswith("zone") and d.startswith("zone") else None
            rows.append({"origin": o, "origin_type": o.split(":")[0], "origin_node": on, "destination": d, "destination_type": d.split(":")[0],
                         "destination_node": dn, "reachable": t is not None, "free_flow_time_sec": None if t is None else round(float(t), 1),
                         "n_alternative_routes": na,
                         "worst_single_closure_detour_sec": None if w is None or w[1] else round(float(w[0]), 1),
                         "disconnected_by_a_single_closure": bool(w[1]) if w else False})
    return pd.DataFrame(rows), per_edge


def criticality(net, g: nx.DiGraph, per_edge: pd.DataFrame, traffic: pd.DataFrame | None, train_end, hospital_paths: Counter) -> pd.DataFrame:
    rid = np.asarray(net.road_id, str)
    eb = nx.edge_betweenness_centrality(g, normalized=True)
    ebw = nx.edge_betweenness_centrality(g, normalized=True, weight="tff")
    out = pd.DataFrame({"road_id": rid, "sim_edge_index": np.arange(net.n_edges)})
    out["edge_betweenness"] = [eb.get((int(u), int(v)), 0.0) if g[int(u)][int(v)]["idx"] == i else 0.0 for i, (u, v) in enumerate(zip(net.source, net.target))]
    out["weighted_betweenness_tff"] = [ebw.get((int(u), int(v)), 0.0) if g[int(u)][int(v)]["idx"] == i else 0.0 for i, (u, v) in enumerate(zip(net.source, net.target))]
    out = out.merge(per_edge, on="sim_edge_index", how="left")
    out["hospital_shortest_paths_using"] = [hospital_paths.get(i, 0) for i in range(net.n_edges)]
    if traffic is not None:
        tr = traffic[traffic["timestamp"] <= train_end]
        agg = tr.groupby("road_id").agg(inflow=("inflow_5min", "sum"), standstill=("true_standstill", "mean"))
        out["demand_weighted_usage_train_share"] = out["road_id"].map(agg["inflow"] / agg["inflow"].sum())
        out["bottleneck_frequency_train"] = out["road_id"].map(agg["standstill"])
    out["parallel_edge_note"] = np.where([g[int(u)][int(v)]["idx"] != i for i, (u, v) in enumerate(zip(net.source, net.target))],
                                         "parallel edge (same node pair); graph metrics on the faster twin", None)
    out["method"] = "exact betweenness on the 517-edge directed simulation graph; closure = remove one edge, free-flow shortest times, zone/hospital/fire OD set"
    return out


def bottlenecks(net, att: pd.DataFrame, traffic: pd.DataFrame, incidents: pd.DataFrame, train_end) -> pd.DataFrame:
    stor = pd.Series(net.storage_veh, index=np.asarray(net.road_id, str))
    rows = []
    for period, df in (("train_only", traffic[traffic["timestamp"] <= train_end]), ("full_period", traffic)):
        d = df.assign(util=df["outflow_5min"] * 12 / df["effective_capacity_vph"].clip(lower=1.0),
                      qshare=df["true_queue_vehicles"] / df["road_id"].map(stor).clip(lower=1.0),
                      delay=df["true_travel_time_sec"] - df["free_flow_time_sec"])
        a = d.groupby("road_id").agg(mean_utilization=("util", "mean"), p95_utilization=("util", lambda s: s.quantile(0.95)),
                                     persistent_queue_share=("qshare", lambda s: float((s > 0.5).mean())),
                                     mean_delay_sec=("delay", "mean"), p95_queue_veh=("true_queue_vehicles", lambda s: s.quantile(0.95)),
                                     inflow=("inflow_5min", "sum"), standstill_share=("true_standstill", "mean"))
        a["demand_concentration_share"] = a["inflow"] / a["inflow"].sum()
        # incident recovery: minutes after incident end until the speed ratio is within 10 % of the road's slot median
        rec = {}
        inc = incidents[incidents["end_time"] <= df["timestamp"].max()]
        if period == "train_only":
            inc = inc[inc["end_time"] <= train_end]
        ratio = (d["true_speed_kph"] / d["free_flow_speed_kph"]).astype(float)
        d = d.assign(ratio=ratio, slot=d["timestamp"].dt.hour * 12 + d["timestamp"].dt.minute // 5)
        med = d.groupby(["road_id", "slot"])["ratio"].median()
        byroad = {r: g.set_index("timestamp")["ratio"] for r, g in d[d["road_id"].isin(set(inc["road_id"]))].groupby("road_id")}
        for r in inc.itertuples():
            s = byroad.get(r.road_id)
            if s is None:
                continue
            after = s[(s.index > r.end_time) & (s.index <= r.end_time + pd.Timedelta(hours=3))]
            if after.empty:
                continue
            target = np.array([med.get((r.road_id, t.hour * 12 + t.minute // 5), np.nan) for t in after.index]) * 0.9
            ok = np.where(after.to_numpy() >= target)[0]
            rec.setdefault(r.road_id, []).append(float((after.index[ok[0]] - r.end_time).total_seconds() / 60) if len(ok) else 180.0)
        a["incident_recovery_min_mean"] = a.index.map(lambda x: float(np.mean(rec[x])) if x in rec else np.nan)
        a["n_incidents"] = a.index.map(lambda x: len(rec.get(x, [])))
        score_cols = ["mean_utilization", "persistent_queue_share", "mean_delay_sec", "demand_concentration_share"]
        a["bottleneck_score"] = a[score_cols].rank(pct=True).mean(axis=1)
        a["is_bottleneck_top10pct"] = a["bottleneck_score"] >= a["bottleneck_score"].quantile(0.9)
        a = a.reset_index().assign(entity_type="road", period=period)
        a = a.merge(att[["road_id", "cluster_id", "control_type", "is_junction_connector"]], on="road_id", how="left")
        rows.append(a)
        # junction clusters: approaches (non-connector edges entering the cluster)
        j = a[~a["is_junction_connector"] & (a["cluster_id"] >= 0)].groupby("cluster_id").agg(
            mean_utilization=("mean_utilization", "max"), persistent_queue_share=("persistent_queue_share", "max"),
            mean_delay_sec=("mean_delay_sec", "max"), demand_concentration_share=("demand_concentration_share", "sum"),
            standstill_share=("standstill_share", "max"), n_approaches=("road_id", "size"))
        j["bottleneck_score"] = j[score_cols].rank(pct=True).mean(axis=1)
        j["is_bottleneck_top10pct"] = j["bottleneck_score"] >= j["bottleneck_score"].quantile(0.9)
        rows.append(j.reset_index().assign(entity_type="junction_cluster", period=period, road_id=None))
    out = pd.concat(rows, ignore_index=True)
    out["ml_safe"] = out["period"] == "train_only"
    out["note"] = np.where(out["ml_safe"], "training period only (days 1-21): may be used as an ML input",
                           "full 30 days: research analytics only; never an ML input (contains validation/test information)")
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"])
    p.add_argument("--max-alternatives", type=int, default=5)
    a = p.parse_args()
    version = a.version if (dataset_dirs(a.version)["synthetic"] / "historical_traffic.parquet").exists() else "v2"
    cfg = load_config(version=version)
    DER.mkdir(parents=True, exist_ok=True)
    net = load_sim_network(cfg)
    att = junction_attributes(net, cfg)
    g = build_graph(net)
    syn = dataset_dirs(version)["synthetic"]
    zones = pd.read_parquet(syn / "demand_zones.parquet")
    cand = pd.read_parquet(syn / "candidate_paths.parquet")
    mv = pd.read_parquet(DER / "intersection_movements.parquet")
    prohibited = set(zip(mv.loc[~mv["is_valid_movement"], "from_road_id"], mv.loc[~mv["is_valid_movement"], "to_road_id"]))
    adj = adjacency(net, mv)
    adj.to_parquet(DER / "road_adjacency.parquet", index=False)
    LOG.info("adjacency %d rows", len(adj))
    alt = alternatives(net, g, cand, zones, prohibited, a.max_alternatives)
    alt.to_parquet(DER / "alternative_paths.parquet", index=False)
    ov = overlap(alt, net)
    ov.to_parquet(DER / "route_overlap.parquet", index=False)
    LOG.info("alternative paths %d (ODs %d), overlap %d", len(alt), alt["od_id"].nunique(), len(ov))
    traffic, split = load_traffic(version, ["timestamp", "road_id", "true_speed_kph", "free_flow_speed_kph", "inflow_5min", "outflow_5min",
                                            "effective_capacity_vph", "true_queue_vehicles", "true_travel_time_sec", "free_flow_time_sec", "true_standstill"])
    train_end = pd.Timestamp(split["train"]["end"])
    dev = ratio_matrix(traffic[["timestamp", "road_id", "true_speed_kph", "free_flow_speed_kph"]], train_end)
    rid_index = {r: i for i, r in enumerate(np.asarray(net.road_id, str))}
    paths = [[rid_index[r] for r in s.split(";") if r] for s in alt["ordered_edge_ids"]]
    lg = nx.DiGraph()
    lg.add_nodes_from(range(net.n_edges))
    lg.add_edges_from((rid_index[f], rid_index[t]) for f, t in zip(mv.loc[mv["is_valid_movement"], "from_road_id"], mv.loc[mv["is_valid_movement"], "to_road_id"]))
    dep = dependencies(net, lg, paths, dev)
    dep.to_parquet(DER / "road_dependencies.parquet", index=False)
    del dev
    LOG.info("dependencies %d rows", len(dep))
    odc, per_edge = od_connectivity(net, g, zones, alt)
    odc.to_parquet(DER / "od_connectivity.parquet", index=False)
    LOG.info("od connectivity %d rows; unreachable %d", len(odc), int((~odc["reachable"]).sum()))
    hosp_use: Counter = Counter()
    if (SUP / "hospitals.parquet").exists():
        h = pd.read_parquet(SUP / "hospitals.parquet")
        h = h[h["network_accessible"]]
        for zn in zone_nodes(zones, g).values():
            sp = nx.single_source_dijkstra_path(g, zn, weight="tff")
            for hn in h["access_sim_node"].dropna().astype(int):
                if hn in sp:
                    hosp_use.update(path_edges(g, sp[hn]))
    crit = criticality(net, g, per_edge, traffic, train_end, hosp_use)
    crit.to_parquet(DER / "road_criticality.parquet", index=False)
    inc = pd.read_parquet(syn / "incidents.parquet")
    bn = bottlenecks(net, att, traffic, inc, train_end)
    bn.to_parquet(DER / "bottlenecks.parquet", index=False)
    summary = {
        "traffic_version": version, "train_end": str(train_end),
        "road_adjacency_rows": len(adj),
        "road_dependencies": dep["relationship_type"].value_counts().to_dict(),
        "historical_correlation_adjacent_median": float(dep.loc[dep["relationship_type"] == "historical_correlation", "dependency_score"].astype(float).median()),
        "alternative_paths": {"rows": len(alt), "ods": int(alt["od_id"].nunique()), "routes_per_od": alt.groupby("od_id").size().value_counts().sort_index().to_dict(),
                              "from_existing_candidates": int((alt["route_source"] == "existing_candidate_path").sum()),
                              "penalty_method_added": int((alt["route_source"] == "penalty_method_alternative").sum()),
                              "illegal_under_mapped_restrictions": int((alt["restriction_status"] != "legal_under_mapped_restrictions").sum()),
                              "not_contiguous": int((~alt["reachable"]).sum()),
                              "parameters": {"max_detour": MAX_DETOUR, "max_jaccard": MAX_JACCARD, "penalty": PENALTY}},
        "route_overlap_rows": len(ov),
        "od_connectivity": {"rows": len(odc), "by_type": {f"{k[0]}->{k[1]}": int(v) for k, v in odc.groupby(["origin_type", "destination_type"]).size().items()},
                            "unreachable": int((~odc["reachable"]).sum()),
                            "disconnected_by_a_single_closure": int(odc["disconnected_by_a_single_closure"].sum())},
        "road_criticality": {"rows": len(crit), "edges_whose_closure_disconnects_some_pair": int((crit["disconnected_pairs"].fillna(0) > 0).sum())},
        "bottlenecks": {"rows": len(bn), "by_period_entity": {f"{k[0]}:{k[1]}": int(v) for k, v in bn.groupby(["period", "entity_type"]).size().items()}},
    }
    write_json(DER / "derived_network_summary.json", summary)
    LOG.info("summary %s", summary)


if __name__ == "__main__":
    main()
