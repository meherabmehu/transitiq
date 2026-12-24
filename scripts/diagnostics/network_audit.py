"""Road-network (GIS) and demand-structure audit of the simulation subnetwork.

Writes
  datasets/validation/v1/network_audit.json
  datasets/validation/v1/demand_audit.json
  docs/audits/figures/{network_betweenness.png, network_closure_impact.png, network_attribute_quality.png,
                       network_short_edges.png, demand_zone_shares.png}

Usage: python scripts/diagnostics/network_audit.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import networkx as nx  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import PROCESSED, REPO_ROOT, SYNTHETIC, VALIDATION, get_logger, load_config, write_json  # noqa: E402

LOG = get_logger("network_audit")
OUT = VALIDATION / "v1"
FIG = REPO_ROOT / "docs" / "audits" / "figures"


def counts(s: pd.Series) -> dict:
    return {str(k): int(v) for k, v in s.value_counts().items()}


def main() -> None:
    cfg = load_config()
    OUT.mkdir(parents=True, exist_ok=True)
    FIG.mkdir(parents=True, exist_ok=True)
    e_all = pd.read_parquet(PROCESSED / "road_edges.parquet").drop(columns=["geometry"])
    nodes = pd.read_parquet(PROCESSED / "road_nodes.parquet").drop(columns=["geometry"])
    e = e_all[e_all["in_sim_subnetwork"]].sort_values("sim_edge_index").reset_index(drop=True)
    rout = e_all[e_all["routable"]]

    def comps(df: pd.DataFrame) -> dict:
        G = nx.MultiDiGraph()
        G.add_edges_from(zip(df["source_node"], df["target_node"]))
        scc = sorted((len(c) for c in nx.strongly_connected_components(G)), reverse=True)
        wcc = sorted((len(c) for c in nx.weakly_connected_components(G)), reverse=True)
        return {"nodes": G.number_of_nodes(), "edges": G.number_of_edges(), "strong_components": len(scc), "largest_scc_nodes": scc[0],
                "largest_scc_share": scc[0] / G.number_of_nodes(), "weak_components": len(wcc), "largest_wcc_nodes": wcc[0]}

    G = nx.DiGraph()
    for r in e.itertuples(index=False):  # parallel edges: keep the fastest for path metrics
        w = float(r.free_flow_time_sec)
        if not G.has_edge(r.source_node, r.target_node) or G[r.source_node][r.target_node]["w"] > w:
            G.add_edge(r.source_node, r.target_node, w=w, road_id=r.road_id)
    indeg = pd.Series(dict(G.in_degree()))
    outdeg = pd.Series(dict(G.out_degree()))
    und = G.to_undirected()
    leg = pd.Series(dict(und.degree()))
    sig_nodes = set(nodes.loc[nodes["highway_tag"].fillna("").str.contains("traffic_signals"), "node_id"])

    # edge betweenness weighted by free-flow time
    eb = nx.edge_betweenness_centrality(G, weight="w", normalized=True)
    e["betweenness"] = [eb.get((s, t), 0.0) for s, t in zip(e["source_node"], e["target_node"])]

    # closure impact: share of ordered zone-node pairs that become disconnected when one edge is removed
    zones = pd.read_parquet(SYNTHETIC / "demand_zones.parquet")
    zn = [n for n in zones["node_id"] if n in G]
    def disconnected_share(H: nx.DiGraph) -> float:
        bad = 0
        for o in zn:
            reach = nx.descendants(H, o)
            bad += sum(1 for d in zn if d != o and d not in reach)
        return bad / max(1, len(zn) * (len(zn) - 1))
    base_disc = disconnected_share(G)
    impact = np.zeros(len(e))
    for i, (s, t) in enumerate(zip(e["source_node"], e["target_node"])):
        if (e["source_node"].eq(s) & e["target_node"].eq(t)).sum() > 1:
            continue  # a parallel edge remains
        d = G[s][t]
        G.remove_edge(s, t)
        impact[i] = disconnected_share(G) - base_disc
        G.add_edge(s, t, **d)
    e["closure_disconnect_share"] = impact

    paths = pd.read_parquet(SYNTHETIC / "candidate_paths.parquet")
    per_od = paths.groupby(["origin_zone", "destination_zone"])
    n_alt = per_od.size()
    overl = []
    for _, g in per_od:
        if len(g) > 1:
            g = g.sort_values("rank")
            a, b = set(g["road_ids"].iloc[0].split(";")), set(g["road_ids"].iloc[1].split(";"))
            overl.append(len(a & b) / max(1, len(a)))
    use = paths.assign(rid=paths["road_ids"].str.split(";")).explode("rid")["rid"].value_counts()
    e["n_candidate_paths"] = e["road_id"].map(use).fillna(0).astype(int)

    short = e["length_m"] < cfg.get("junctions", {}).get("connector_max_length_m", 25)
    tff = e["free_flow_time_sec"]
    rep = {
        "full_network": {**comps(e_all), "routable": comps(rout), "highway_class_counts": counts(e_all["highway_class"])},
        "simulation_subnetwork": {
            **comps(e), "bbox_s_n_w_e": None, "total_length_km": float(e["length_m"].sum() / 1000),
            "highway_class_counts": counts(e["highway_class"]),
            "length_m": {q: float(e["length_m"].quantile(p)) for q, p in [("p05", .05), ("p25", .25), ("median", .5), ("p75", .75), ("p95", .95)]},
            "edges_shorter_than_20m": int((e["length_m"] < 20).sum()), "edges_shorter_than_25m": int(short.sum()),
            "edges_shorter_than_40m": int((e["length_m"] < 40).sum()),
            "edges_free_flow_time_below_10s": int((tff < 10).sum()), "edges_free_flow_time_below_30s": int((tff < 30).sum()),
            "in_degree_counts": counts(indeg), "out_degree_counts": counts(outdeg), "undirected_leg_counts": counts(leg),
            "dead_end_nodes_out_degree_0": int((outdeg == 0).sum()), "source_only_nodes_in_degree_0": int((indeg == 0).sum()),
            "nodes_tagged_traffic_signals": int(len(sig_nodes & set(G.nodes))),
            "attribute_imputation_share": {"lanes_imputed": float(e["lanes_imputed"].mean()), "speed_imputed": float(e["speed_imputed"].mean()),
                                           "capacity_imputed": float(e["capacity_imputed"].mean())},
            "lanes_method_counts": counts(e["lanes_method"]), "speed_method_counts": counts(e["speed_method"]),
            "capacity_method_counts": counts(e["capacity_method"]), "attribute_quality_counts": counts(e["attribute_quality"]),
            "oneway_share": float(e["oneway"].mean()),
        },
        "centrality": {
            "edge_betweenness_top15": e.nlargest(15, "betweenness")[["road_id", "road_name", "highway_class", "length_m", "betweenness"]].to_dict("records"),
            "betweenness_gini": float(_gini(e["betweenness"].to_numpy())),
        },
        "redundancy": {
            "zone_nodes": len(zn), "baseline_disconnected_zone_pair_share": base_disc,
            "edges_whose_closure_disconnects_any_zone_pair": int((impact > 0).sum()),
            "max_closure_disconnect_share": float(impact.max()),
            "closure_critical_top10": e.nlargest(10, "closure_disconnect_share")[["road_id", "road_name", "highway_class", "closure_disconnect_share"]].to_dict("records"),
            "candidate_paths_per_od": counts(n_alt), "od_pairs_with_single_path": int((n_alt == 1).sum()), "od_pairs": int(len(n_alt)),
            "rank1_rank2_edge_overlap_median": float(np.median(overl)) if overl else None,
            "edges_on_no_candidate_path": int((e["n_candidate_paths"] == 0).sum()),
        },
        "notes": ["Turn restrictions and lane-level connectivity are not modelled (OSM restrictions are sparse; see road_network_metadata.json).",
                  "Closure impact uses the free-flow directed graph between zone loading nodes; parallel edges are treated as redundant."],
    }
    write_json(OUT / "network_audit.json", rep)

    # ---------------- demand audit ----------------
    od = pq.read_table(SYNTHETIC / "od_demand.parquet", columns=["timestamp", "origin_zone", "destination_zone", "realized_trips"]).to_pandas()
    tot = od["realized_trips"].sum()
    pr = od.groupby("origin_zone")["realized_trips"].sum() / tot
    at = od.groupby("destination_zone")["realized_trips"].sum() / tot
    ztype = zones.set_index("zone_id")["zone_type"]
    pair = od.groupby(["origin_zone", "destination_zone"])["realized_trips"].sum()
    best = paths[paths["rank"] == 0].set_index(["origin_zone", "destination_zone"])
    lens = e.set_index("road_id")["length_m"]
    best_len = best["road_ids"].map(lambda s: float(lens.reindex(s.split(";")).sum()))
    w = pair.reindex(best.index).fillna(0)
    def wq(x: pd.Series, wt: pd.Series, q: float) -> float:
        o = np.argsort(x.to_numpy())
        cw = np.cumsum(wt.to_numpy()[o]) / wt.sum()
        return float(x.to_numpy()[o][np.searchsorted(cw, q)])
    is_gw = lambda z: ztype.reindex(z).eq("gateway").to_numpy()  # noqa: E731
    o_gw, d_gw = is_gw(pair.index.get_level_values(0)), is_gw(pair.index.get_level_values(1))
    daily = od.groupby(od["timestamp"].dt.date)["realized_trips"].sum()
    dem = {
        "zones": counts(zones["zone_type"]), "total_trips": int(tot), "daily_trips": {"mean": float(daily.mean()), "min": float(daily.min()), "max": float(daily.max())},
        "production_share_max": float(pr.max()), "attraction_share_max": float(at.max()),
        "production_share_top5": pr.nlargest(5).round(4).to_dict(), "attraction_share_top5": at.nlargest(5).round(4).to_dict(),
        "gateway_trip_shares": {"internal_internal": float(pair[~o_gw & ~d_gw].sum() / tot), "gateway_involved": float(pair[o_gw | d_gw].sum() / tot),
                                "gateway_gateway": float(pair[o_gw & d_gw].sum() / tot)},
        "intrazonal_trips": int(pair[pair.index.get_level_values(0) == pair.index.get_level_values(1)].sum()),
        "shortest_path_length_km_trip_weighted": {"p25": wq(best_len, w, .25) / 1000, "median": wq(best_len, w, .5) / 1000, "p75": wq(best_len, w, .75) / 1000, "p95": wq(best_len, w, .95) / 1000},
        "shortest_path_free_flow_min_trip_weighted": {"median": wq(best["free_flow_time_sec"], w, .5) / 60, "p95": wq(best["free_flow_time_sec"], w, .95) / 60},
        "hourly_share": (od.groupby(od["timestamp"].dt.hour)["realized_trips"].sum() / tot).round(4).to_dict(),
        "weekday_vs_weekend_mean_daily": {str(k): float(v) for k, v in daily.groupby(pd.to_datetime(pd.Series(daily.index)).dt.day_name().isin(cfg["demand"]["weekend_days"]).to_numpy()).mean().items()},
        "notes": ["Zone weights come from OSM POI counts (proxy); no observed OD survey is used.",
                  "Trip lengths are inside the ~4 km simulation window; through-trips enter/leave at gateway zones."],
    }
    write_json(OUT / "demand_audit.json", dem)

    # ---------------- maps ----------------
    g = gpd.read_file(PROCESSED / "sim_edges.geojson").merge(e[["road_id", "betweenness", "closure_disconnect_share", "lanes_imputed", "length_m"]], on="road_id", suffixes=("", "_a"))
    g = g.to_crs(32646)
    zg = gpd.GeoDataFrame(zones, geometry=gpd.points_from_xy(zones["lon"], zones["lat"]), crs=4326).to_crs(32646)
    def basemap(ax):
        g.plot(ax=ax, color="#d0d0d0", linewidth=0.6)
        ax.set_axis_off()
    fig, ax = plt.subplots(figsize=(8, 8))
    basemap(ax)
    g.plot(ax=ax, column="betweenness", cmap="viridis", linewidth=0.5 + 6 * g["betweenness"] / g["betweenness"].max(), legend=True,
           legend_kwds={"label": "edge betweenness (free-flow time weighted)", "shrink": 0.6})
    ax.set_title("Simulation subnetwork: edge betweenness (OSM-derived, synthetic study)")
    fig.savefig(FIG / "network_betweenness.png", dpi=130, bbox_inches="tight"); plt.close(fig)
    fig, ax = plt.subplots(figsize=(8, 8))
    basemap(ax)
    crit = g[g["closure_disconnect_share"] > 0]
    if len(crit):
        crit.plot(ax=ax, column="closure_disconnect_share", cmap="Reds", linewidth=2.5, legend=True,
                  legend_kwds={"label": "share of zone pairs disconnected by closing the edge", "shrink": 0.6})
    zg.plot(ax=ax, color="black", markersize=12)
    ax.set_title("Closure-critical edges (no alternative route between some zones)")
    fig.savefig(FIG / "network_closure_impact.png", dpi=130, bbox_inches="tight"); plt.close(fig)
    fig, ax = plt.subplots(figsize=(8, 8))
    basemap(ax)
    g[g["lanes_imputed"]].plot(ax=ax, color="#e08a00", linewidth=1.2, label="lanes imputed")
    g[~g["lanes_imputed"]].plot(ax=ax, color="#1f5fa8", linewidth=1.6, label="lanes from OSM")
    ax.legend(loc="lower left")
    ax.set_title("Attribute provenance: lane counts")
    fig.savefig(FIG / "network_attribute_quality.png", dpi=130, bbox_inches="tight"); plt.close(fig)
    fig, ax = plt.subplots(figsize=(8, 8))
    basemap(ax)
    g[g["length_m"] < 25].plot(ax=ax, color="crimson", linewidth=3, label="edge < 25 m (junction connector)")
    ax.legend(loc="lower left")
    ax.set_title(f"Short edges: {int((e['length_m'] < 25).sum())} of {len(e)} simulation edges are < 25 m")
    fig.savefig(FIG / "network_short_edges.png", dpi=130, bbox_inches="tight"); plt.close(fig)
    fig, ax = plt.subplots(figsize=(10, 4))
    idx = pr.index.union(at.index)
    x = np.arange(len(idx))
    ax.bar(x - 0.2, pr.reindex(idx).fillna(0), 0.4, label="production share", color="#1f5fa8")
    ax.bar(x + 0.2, at.reindex(idx).fillna(0), 0.4, label="attraction share", color="#e08a00")
    ax.set_xticks(x, idx, rotation=90, fontsize=7)
    ax.set_ylabel("share of trips")
    ax.legend()
    ax.set_title("Synthetic demand: zone production / attraction shares (30 days, V1)")
    fig.savefig(FIG / "demand_zone_shares.png", dpi=130, bbox_inches="tight"); plt.close(fig)
    LOG.info("Network and demand audit written")


def _gini(x: np.ndarray) -> float:
    x = np.sort(np.asarray(x, float))
    n = len(x)
    return float((2 * np.arange(1, n + 1) - n - 1).dot(x) / (n * x.sum())) if x.sum() > 0 else 0.0


if __name__ == "__main__":
    main()
