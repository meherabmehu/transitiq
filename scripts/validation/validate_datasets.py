"""Automated validation of all Phase 1 datasets.

Writes:
    datasets/validation/network_validation.json
    datasets/validation/traffic_validation.json
    datasets/validation/quality_report.md
    datasets/validation/figures/*.png

Thresholds are fixed in this file and must not be relaxed to make a check pass.
Exit code 1 if any check fails.
"""

from __future__ import annotations

import argparse
import copy
import sys
from itertools import islice
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import PROCESSED, SCENARIO_DIR, SYNTHETIC, VALIDATION, ensure_dirs, get_logger, load_config, read_json, write_json  # noqa: E402

LOG = get_logger("validate")
FIG = VALIDATION / "figures"

REQUIRED_TRAFFIC_COLUMNS = [
    "timestamp", "road_id", "source_node", "target_node", "edge_key", "road_type", "length_m", "lanes",
    "free_flow_speed_kph", "capacity_vph", "effective_capacity_vph", "vehicle_count_5min", "flow_vph", "inflow_5min",
    "outflow_5min", "avg_speed_kph", "free_flow_time_sec", "travel_time_sec", "volume_capacity_ratio",
    "queue_length_vehicles", "congestion_level", "hour", "minute", "day_of_week", "is_weekend", "is_peak_hour",
    "rain_intensity", "incident_active", "incident_type", "road_closed", "data_quality_flag", "data_source",
    "simulation_seed", "scenario_id",
]
CONSERVATION_TOL = 1e-2       # vehicles, per edge-interval (float32 storage rounding)
NETWORK_CONSERVATION_TOL = 1.0  # vehicles, network-wide cumulative
MAX_SPEED_FACTOR = 1.1        # observed speed may not exceed 1.1 x free-flow speed (noise bound)


class Checks:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, group: str, name: str, passed: bool, detail: object = None) -> None:
        self.items.append({"group": group, "check": name, "passed": bool(passed), "detail": detail})
        if not passed:
            LOG.warning("FAIL %s / %s: %s", group, name, detail)

    @property
    def n_failed(self) -> int:
        return sum(not i["passed"] for i in self.items)


# ======================================================================
# Network
# ======================================================================
def validate_network(cfg: dict, chk: Checks) -> dict:
    import osmnx as ox
    from shapely import wkb  # noqa: F401  (geometry validity via geopandas)
    import geopandas as gpd

    edges = gpd.read_parquet(PROCESSED / "road_edges.parquet")
    nodes = gpd.read_parquet(PROCESSED / "road_nodes.parquet")
    G = nx.MultiDiGraph()
    G.add_edges_from(zip(edges["source_node"], edges["target_node"], edges["edge_key"]))
    sim = edges[edges["in_sim_subnetwork"]]
    S = nx.MultiDiGraph()
    S.add_edges_from(zip(sim["source_node"], sim["target_node"], sim["edge_key"]))

    hw = edges["highway_class"].astype(str).value_counts().to_dict()
    deg = dict(G.degree())
    isolated = int(((edges["source_node"].map(deg) <= 2) & (edges["target_node"].map(deg) <= 2) & (edges["source_node"].map(deg) + edges["target_node"].map(deg) <= 2)).sum())
    wcc = nx.number_weakly_connected_components(G)
    scc_sizes = sorted((len(c) for c in nx.strongly_connected_components(G)), reverse=True)

    # Reachability on random node pairs (full network) and all zone pairs (simulation network).
    rng = np.random.default_rng(0)
    node_list = nodes["node_id"].to_numpy()
    pairs = rng.choice(node_list, size=(300, 2))
    Gd = nx.DiGraph()
    for u, v, t in zip(edges["source_node"], edges["target_node"], edges["free_flow_time_sec"]):
        if not Gd.has_edge(u, v) or t < Gd[u][v]["w"]:
            Gd.add_edge(u, v, w=float(t))
    reach = sum(nx.has_path(Gd, int(a), int(b)) for a, b in pairs if a != b)
    sd = nx.DiGraph()
    for u, v, t, ln in zip(sim["source_node"], sim["target_node"], sim["free_flow_time_sec"], sim["length_m"]):
        if not sd.has_edge(u, v) or t < sd[u][v]["w"]:
            sd.add_edge(u, v, w=float(t), length=float(ln))

    # Landmark coverage.
    lm = {}
    for name, (lat, lon) in cfg["network"]["landmarks"].items():
        dist_all = ox.distance.great_circle(lat, lon, nodes["lat"].to_numpy(), nodes["lon"].to_numpy())
        simn = nodes[nodes["in_sim_subnetwork"]]
        dist_sim = ox.distance.great_circle(lat, lon, simn["lat"].to_numpy(), simn["lon"].to_numpy())
        lm[name] = {"nearest_node_m": round(float(dist_all.min()), 1), "nearest_sim_node_m": round(float(dist_sim.min()), 1),
                    "nearest_sim_node_id": int(simn["node_id"].iloc[int(np.argmin(dist_sim))]),
                    "covered": bool(dist_sim.min() <= cfg["network"]["landmark_max_snap_m"])}

    # Demonstration corridors: diverse alternatives in the simulation network.
    from scripts.generation.network_model import path_overlap
    corridors = {}
    sim_idx = {(int(u), int(v)): i for i, (u, v) in enumerate(zip(sim["source_node"], sim["target_node"]))}
    lengths = sim["length_m"].to_numpy()
    for a, b in [("Shyamoli", "Mohakhali"), ("Farmgate", "Agargaon"), ("Mohakhali", "Farmgate"), ("Agargaon", "Bijoy Sarani")]:
        o, d = lm[a]["nearest_sim_node_id"], lm[b]["nearest_sim_node_id"]
        found = []
        for p in islice(nx.shortest_simple_paths(sd, o, d, weight="w"), 30):
            e = np.array([sim_idx[(x, y)] for x, y in zip(p[:-1], p[1:])])
            if all(path_overlap(e, f, lengths) <= 0.8 for f in found):
                found.append(e)
            if len(found) == 3:
                break
        corridors[f"{a} -> {b}"] = [{"free_flow_time_min": round(float(sim["free_flow_time_sec"].to_numpy()[e].sum() / 60), 2),
                                     "length_km": round(float(lengths[e].sum() / 1000), 3), "n_edges": int(len(e))} for e in found]
        chk.add("network", f"corridor {a}->{b} has >= 2 diverse alternatives", len(found) >= 2, len(found))

    sim_scc = nx.is_strongly_connected(S)
    report = {
        "full_network": {
            "n_intersections": int(len(nodes)), "n_junctions_street_count_ge3": int(nodes["is_junction"].sum()),
            "n_directed_segments": int(len(edges)),
            "n_unique_road_names": int(edges["road_name"].dropna().nunique()),
            "total_directed_length_km": round(float(edges["length_m"].sum() / 1000), 2),
            "highway_class_distribution": hw,
            "oneway_segments": int(edges["oneway"].sum()),
            "missing_maxspeed_pct": round(float(edges["maxspeed_original_kph"].isna().mean() * 100), 2),
            "missing_lanes_pct": round(float(edges["lanes_original"].isna().mean() * 100), 2),
            "restricted_segments_not_routable": int((~edges["routable"]).sum()),
            "invalid_geometries": int((~edges.geometry.is_valid).sum() + edges.geometry.is_empty.sum()),
            "duplicate_road_ids": int(edges["road_id"].duplicated().sum()),
            "weakly_connected_components": int(wcc),
            "strongly_connected_components": int(len(scc_sizes)),
            "largest_scc_nodes": int(scc_sizes[0]), "nodes_outside_largest_scc": int(len(nodes) - scc_sizes[0]),
            "random_od_pairs_tested": int(len(pairs)), "random_od_pairs_reachable": int(reach),
            "isolated_segments": isolated,
            "free_flow_time_sec_min": float(edges["free_flow_time_sec"].min()),
            "free_flow_time_sec_max": float(edges["free_flow_time_sec"].max()),
            "coordinate_bounds": {"lat_min": float(nodes["lat"].min()), "lat_max": float(nodes["lat"].max()),
                                  "lon_min": float(nodes["lon"].min()), "lon_max": float(nodes["lon"].max())},
            "max_abs_length_difference_m_osmnx_vs_utm": float((edges["length_m"] - edges["length_projected_m"]).abs().max()),
        },
        "simulation_subnetwork": {
            "n_nodes": int(sim[["source_node", "target_node"]].stack().nunique()),
            "n_directed_edges": int(len(sim)), "total_length_km": round(float(sim["length_m"].sum() / 1000), 2),
            "strongly_connected": bool(sim_scc),
            "highway_class_distribution": sim["highway_class"].astype(str).value_counts().to_dict(),
            "lanes_imputed_pct": round(float(sim["lanes_imputed"].mean() * 100), 2),
            "maxspeed_missing_pct": round(float(sim["maxspeed_original_kph"].isna().mean() * 100), 2),
            "capacity_vph_min": float(sim["capacity_vph"].min()), "capacity_vph_max": float(sim["capacity_vph"].max()),
            "edges_shorter_than_20m": int((sim["length_m"] < 20).sum()),
        },
        "landmark_coverage": lm,
        "demonstration_corridors": corridors,
        "turn_restrictions": "not processed (documented limitation)",
    }
    f = report["full_network"]
    chk.add("network", "no duplicate directed edge ids", f["duplicate_road_ids"] == 0, f["duplicate_road_ids"])
    chk.add("network", "no invalid geometries", f["invalid_geometries"] == 0, f["invalid_geometries"])
    chk.add("network", "single weakly connected component", f["weakly_connected_components"] == 1, f["weakly_connected_components"])
    chk.add("network", ">= 95 % random OD pairs reachable", reach >= 0.95 * len(pairs), f"{reach}/{len(pairs)}")
    chk.add("network", "simulation subnetwork strongly connected", sim_scc)
    chk.add("network", "simulation subnetwork >= 200 edges", len(sim) >= 200, len(sim))
    chk.add("network", "all landmarks covered by simulation network", all(v["covered"] for v in lm.values()),
            {k: v["nearest_sim_node_m"] for k, v in lm.items()})
    chk.add("network", "positive lengths, capacities and speeds",
            bool((edges["length_m"] > 0).all() and (edges["capacity_vph"] > 0).all() and (edges["free_flow_speed_kph"] > 0).all()))
    chk.add("network", "lanes within [1, max]", bool(edges["lanes"].between(1, cfg["road_attributes"]["max_lanes_per_direction"]).all()))
    write_json(VALIDATION / "network_validation.json", {"checks": [i for i in chk.items if i["group"] == "network"], **report})
    return report


# ======================================================================
# Traffic
# ======================================================================
def validate_traffic(cfg: dict, chk: Checks, determinism: bool) -> dict:
    path = SYNTHETIC / "historical_traffic.parquet"
    pf = pq.ParquetFile(path)
    schema_cols = pf.schema_arrow.names
    missing_cols = [c for c in REQUIRED_TRAFFIC_COLUMNS if c not in schema_cols]
    chk.add("traffic", "required columns present", not missing_cols, missing_cols)
    sim_ids = set(pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "in_sim_subnetwork"]).query("in_sim_subnetwork")["road_id"].astype(str))
    interval = pd.Timedelta(minutes=cfg["simulation"]["interval_minutes"])

    agg = {"rows": 0, "dup_keys": 0, "bad_road_refs": 0, "neg_counts": 0, "neg_queue": 0, "speed_violations": 0,
           "inf_values": 0, "closed_inflow": 0.0, "closed_rows": 0, "max_conservation_err": 0.0,
           "max_carryover_err": 0.0, "tt_speed_inconsistent": 0, "bad_congestion": 0, "neg_capacity": 0,
           "bad_ts_steps": 0, "weekend_mismatch": 0, "occupancy_over_storage": 0}
    missing_counts: dict[str, int] = {}
    flag_counts: dict[str, int] = {}
    prof_rows = []
    prev_last_ts, prev_end_occ = None, None
    roads_per_ts = set()
    weekend_days = set(cfg["demand"]["weekend_days"])
    for rg in range(pf.num_row_groups):
        df = pf.read_row_group(rg).to_pandas()
        agg["rows"] += len(df)
        agg["dup_keys"] += int(df.duplicated(["timestamp", "road_id"]).sum())
        agg["bad_road_refs"] += int((~df["road_id"].astype(str).isin(sim_ids)).sum())
        ts = df["timestamp"].drop_duplicates().sort_values()
        steps = ts.diff().dropna()
        agg["bad_ts_steps"] += int((steps != interval).sum())
        if prev_last_ts is not None and ts.iloc[0] - prev_last_ts != interval:
            agg["bad_ts_steps"] += 1
        prev_last_ts = ts.iloc[-1]
        roads_per_ts.update(df.groupby("timestamp")["road_id"].nunique().unique().tolist())
        num = df.select_dtypes(include=[np.number])
        agg["inf_values"] += int(np.isinf(num.to_numpy(dtype=float, na_value=np.nan)).sum())
        agg["neg_counts"] += int((df["vehicle_count_5min"].fillna(0) < 0).sum() + (df["inflow_5min"] < -1e-6).sum() + (df["outflow_5min"] < -1e-6).sum())
        agg["neg_queue"] += int((df["queue_length_vehicles"].fillna(0) < -1e-6).sum() + (df["true_queue_vehicles"] < -1e-6).sum())
        agg["speed_violations"] += int(((df["avg_speed_kph"] < 0) | (df["avg_speed_kph"] > df["free_flow_speed_kph"] * MAX_SPEED_FACTOR + 1e-3)).sum())
        tt_expected = df["length_m"] / df["avg_speed_kph"] * 3.6
        agg["tt_speed_inconsistent"] += int(((tt_expected - df["travel_time_sec"]).abs() > 0.01 * tt_expected + 0.01).sum())
        agg["bad_congestion"] += int((~df["congestion_level"].dropna().isin([0, 1, 2, 3])).sum())
        agg["neg_capacity"] += int(((df["capacity_vph"] <= 0) | (df["effective_capacity_vph"] < 0)).sum())
        names = df["timestamp"].dt.day_name()
        agg["weekend_mismatch"] += int((names.isin(weekend_days) != df["is_weekend"]).sum())
        closed = df["road_closed"]
        agg["closed_rows"] += int(closed.sum())
        agg["closed_inflow"] += float(df.loc[closed, "inflow_5min"].sum())
        # Per-edge conservation: end occupancy = start occupancy + inflow - outflow; carry-over between intervals.
        end_occ = df["running_vehicles"].astype(float) + df["true_queue_vehicles"].astype(float)
        err = (df["occupancy_start_vehicles"].astype(float) + df["inflow_5min"].astype(float) - df["outflow_5min"].astype(float) - end_occ).abs()
        agg["max_conservation_err"] = max(agg["max_conservation_err"], float(err.max()))
        n_e = df["road_id"].nunique()
        start = df["occupancy_start_vehicles"].to_numpy(float).reshape(-1, n_e)
        endm = end_occ.to_numpy().reshape(-1, n_e)
        carry = np.abs(start[1:] - endm[:-1]).max() if len(start) > 1 else 0.0
        if prev_end_occ is not None:
            carry = max(carry, float(np.abs(start[0] - prev_end_occ).max()))
        prev_end_occ = endm[-1]
        agg["max_carryover_err"] = max(agg["max_carryover_err"], float(carry))
        for c in ["vehicle_count_5min", "flow_vph", "avg_speed_kph", "travel_time_sec", "volume_capacity_ratio", "queue_length_vehicles", "congestion_level"]:
            missing_counts[c] = missing_counts.get(c, 0) + int(df[c].isna().sum())
        for k, v in df["data_quality_flag"].value_counts().items():
            flag_counts[k] = flag_counts.get(k, 0) + int(v)
        prof_rows.append(df.groupby(["hour", "is_weekend", "road_type"], observed=True).agg(
            speed_mean=("avg_speed_kph", "mean"), flow_mean=("flow_vph", "mean"), queue_mean=("true_queue_vehicles", "mean"),
            vc_mean=("volume_capacity_ratio", "mean"), n=("road_id", "size"),
            cong_severe=("congestion_level", lambda s: float((s == 3).mean()))).reset_index())

    n_rows = agg["rows"]
    chk.add("traffic", "no duplicate (timestamp, road_id)", agg["dup_keys"] == 0, agg["dup_keys"])
    chk.add("traffic", "all road ids valid simulation edges", agg["bad_road_refs"] == 0, agg["bad_road_refs"])
    chk.add("traffic", "regular 5-minute timestamps", agg["bad_ts_steps"] == 0, agg["bad_ts_steps"])
    chk.add("traffic", "complete road coverage per timestamp", roads_per_ts == {len(sim_ids)}, sorted(roads_per_ts))
    chk.add("traffic", "no infinite values", agg["inf_values"] == 0, agg["inf_values"])
    chk.add("traffic", "no negative vehicle counts/flows", agg["neg_counts"] == 0, agg["neg_counts"])
    chk.add("traffic", "no negative queues", agg["neg_queue"] == 0, agg["neg_queue"])
    chk.add("traffic", "speeds within [0, 1.1 x free-flow]", agg["speed_violations"] == 0, agg["speed_violations"])
    chk.add("traffic", "travel time consistent with speed and length", agg["tt_speed_inconsistent"] == 0, agg["tt_speed_inconsistent"])
    chk.add("traffic", "congestion levels in {0,1,2,3}", agg["bad_congestion"] == 0, agg["bad_congestion"])
    chk.add("traffic", "positive capacities", agg["neg_capacity"] == 0, agg["neg_capacity"])
    chk.add("traffic", "weekend flag matches configured weekend days", agg["weekend_mismatch"] == 0, agg["weekend_mismatch"])
    chk.add("traffic", "closed roads receive no inflow", agg["closed_inflow"] <= 1e-6, {"closed_rows": agg["closed_rows"], "inflow": agg["closed_inflow"]})
    chk.add("traffic", "per-edge vehicle conservation", agg["max_conservation_err"] <= CONSERVATION_TOL, round(agg["max_conservation_err"], 5))
    chk.add("traffic", "occupancy carried over between intervals", agg["max_carryover_err"] <= CONSERVATION_TOL, round(agg["max_carryover_err"], 5))

    ns = pd.read_parquet(SYNTHETIC / "network_state.parquet")
    balance = ns["cum_generated"] - (ns["cum_completed"] + ns["cum_diverted_closure"] + ns["cum_diverted_gridlock"]
                                     + ns["cum_unserved"] + ns["cum_in_network"] + ns["cum_waiting_at_origin"])
    chk.add("traffic", "network-wide vehicle conservation", float(balance.abs().max()) <= NETWORK_CONSERVATION_TOL, round(float(balance.abs().max()), 4))
    last = ns.iloc[-1]
    div_share = (last["cum_diverted_closure"] + last["cum_diverted_gridlock"]) / last["cum_generated"]
    chk.add("traffic", "diverted trips <= 3 % of generated", div_share <= 0.03, round(float(div_share), 5))

    inc = pd.read_parquet(SYNTHETIC / "incidents.parquet")
    chk.add("traffic", "incident road ids valid", bool(inc["road_id"].isin(sim_ids).all()))
    chk.add("traffic", "incident end after start", bool((inc["end_time"] > inc["start_time"]).all()))

    det = {}
    if determinism:
        det = check_determinism(cfg, chk)

    prof = pd.concat(prof_rows)
    write_profiles(prof, inc, ns)
    report = {
        "rows": n_rows, "columns": len(schema_cols), "row_groups": pf.num_row_groups,
        "missing_value_rates_pct": {k: round(v / n_rows * 100, 3) for k, v in missing_counts.items()},
        "data_quality_flags": flag_counts, "closed_road_rows": agg["closed_rows"],
        "max_edge_conservation_error_veh": agg["max_conservation_err"], "max_carryover_error_veh": agg["max_carryover_err"],
        "network_balance_max_abs_error_veh": float(balance.abs().max()),
        "final_network_counters": {k: float(v) for k, v in last.items() if k.startswith("cum_")},
        "diverted_share": float(div_share), "n_incidents": int(len(inc)),
        "incidents_by_type": inc["incident_type"].value_counts().to_dict(),
        "determinism": det,
    }
    write_json(VALIDATION / "traffic_validation.json", {"checks": [i for i in chk.items if i["group"] == "traffic"], **report})
    return report


def check_determinism(cfg: dict, chk: Checks) -> dict:
    """Same seed reproduces day 1 exactly; a different seed differs meaningfully."""
    from scripts.generation.generate_traffic import run
    import logging
    meta = read_json(SYNTHETIC / "generation_metadata.json")
    c = copy.deepcopy(meta["config_snapshot"])
    logging.disable(logging.INFO)
    try:
        same = run(meta["seed"], 1, meta["interval_minutes"], Path("."), c, write_outputs=False)["last_day"]
        other = run(meta["seed"] + 1, 1, meta["interval_minutes"], Path("."), c, write_outputs=False)["last_day"]
    finally:
        logging.disable(logging.NOTSET)
    stored = pq.ParquetFile(SYNTHETIC / "historical_traffic.parquet").read_row_group(0).to_pandas()
    cols = ["avg_speed_kph", "flow_vph", "true_queue_vehicles", "inflow_5min", "outflow_5min"]
    identical = all(np.allclose(stored[c].to_numpy(float, na_value=np.nan), same[c].to_numpy(float, na_value=np.nan), equal_nan=True) for c in cols)
    diff = float(np.nanmean(np.abs(same["outflow_5min"].to_numpy(float) - other["outflow_5min"].to_numpy(float))))
    rel = diff / max(float(np.nanmean(same["outflow_5min"].to_numpy(float))), 1e-9)
    chk.add("traffic", "same seed reproduces identical data (day 1)", identical)
    chk.add("traffic", "different seed produces different data", rel > 0.01, round(rel, 4))
    return {"same_seed_identical": identical, "different_seed_mean_abs_outflow_diff_relative": rel}


def write_profiles(prof: pd.DataFrame, inc: pd.DataFrame, ns: pd.DataFrame) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ensure_dirs(FIG)
    w = lambda g, c: np.average(g[c].fillna(g[c].mean() if g[c].notna().any() else 0), weights=g["n"])  # noqa: E731
    by_hour = prof.groupby(["hour", "is_weekend"]).apply(lambda g: pd.Series({
        "speed": w(g, "speed_mean"), "flow": w(g, "flow_mean"), "queue": w(g, "queue_mean"), "vc": w(g, "vc_mean")}), include_groups=False).reset_index()
    fig, axes = plt.subplots(2, 2, figsize=(11, 7))
    for (col, title), ax in zip([("speed", "Mean observed speed (km/h)"), ("flow", "Mean flow (veh/h per edge)"),
                                 ("queue", "Mean queue (veh per edge)"), ("vc", "Mean capacity utilisation (v/c)")], axes.ravel()):
        for wk, lab in [(False, "weekday"), (True, "weekend")]:
            sub = by_hour[by_hour["is_weekend"] == wk]
            ax.plot(sub["hour"], sub[col], marker="o", ms=3, label=lab)
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("hour (Asia/Dhaka)")
        ax.grid(alpha=0.3)
    axes[0, 0].legend()
    fig.suptitle("Synthetic historical traffic profiles (SIMULATED, not observed)", fontsize=11)
    fig.tight_layout()
    fig.savefig(FIG / "hourly_profiles.png", dpi=110)
    plt.close(fig)

    by_type = prof.groupby("road_type").apply(lambda g: pd.Series({"severe_share": w(g, "cong_severe"), "speed": w(g, "speed_mean")}), include_groups=False)
    fig, ax = plt.subplots(figsize=(7, 3.5))
    by_type["severe_share"].sort_values().plot.barh(ax=ax, color="#b5523b")
    ax.set_xlabel("share of observations with severe congestion (level 3)")
    ax.set_title("Congestion by road type (SIMULATED)", fontsize=10)
    fig.tight_layout()
    fig.savefig(FIG / "congestion_by_road_type.png", dpi=110)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(11, 3.5))
    inc["incident_type"].value_counts().plot.bar(ax=axes[0], color="#3b6fb5")
    axes[0].set_title("Synthetic incidents by type (30 days)", fontsize=10)
    ns2 = ns.copy()
    ns2["in_network"] = ns2["cum_in_network"]
    axes[1].plot(ns2["timestamp"], ns2["in_network"], lw=0.6)
    axes[1].set_title("Vehicles in the subnetwork (SIMULATED)", fontsize=10)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(FIG / "incidents_and_load.png", dpi=110)
    plt.close(fig)
    by_hour.to_csv(VALIDATION / "profile_by_hour.csv", index=False, lineterminator="\n")
    by_type.to_csv(VALIDATION / "profile_by_road_type.csv", lineterminator="\n")


# ======================================================================
# Features / targets / split
# ======================================================================
def validate_features(cfg: dict, chk: Checks) -> dict:
    man = read_json(SYNTHETIC / "split_manifest.json")
    fpf = pq.ParquetFile(SYNTHETIC / "traffic_features.parquet")
    tpf = pq.ParquetFile(SYNTHETIC / "traffic_targets.parquet")
    hpf = pq.ParquetFile(SYNTHETIC / "historical_traffic.parquet")
    chk.add("features", "feature/target/traffic row counts match", fpf.metadata.num_rows == tpf.metadata.num_rows == hpf.metadata.num_rows,
            [fpf.metadata.num_rows, tpf.metadata.num_rows, hpf.metadata.num_rows])
    # Check lag / target alignment on two consecutive days (crossing a day boundary).
    rg = min(3, hpf.num_row_groups - 2)
    h = pd.concat([hpf.read_row_group(i, columns=["timestamp", "road_id", "avg_speed_kph"]).to_pandas() for i in (rg, rg + 1)])
    f = pd.concat([fpf.read_row_group(i, columns=["timestamp", "road_id", "speed_lag_5min", "speed_lag_15min", "speed_roll_mean_15min"]).to_pandas() for i in (rg, rg + 1)])
    t = pd.concat([tpf.read_row_group(i, columns=["timestamp", "road_id", "target_speed_5min", "target_speed_15min", "target_speed_30min"]).to_pandas() for i in (rg, rg + 1)])
    sp = h.pivot(index="timestamp", columns="road_id", values="avg_speed_kph").sort_index()
    def mat(df, col):
        return df.pivot(index="timestamp", columns="road_id", values=col).sort_index()[sp.columns].to_numpy(float)
    s = sp.to_numpy(float)
    eq = lambda a, b: bool(np.allclose(a, b, equal_nan=True, atol=1e-3))  # noqa: E731
    chk.add("features", "speed_lag_5min equals speed at t-1", eq(mat(f, "speed_lag_5min")[1:], s[:-1]))
    chk.add("features", "speed_lag_15min equals speed at t-3", eq(mat(f, "speed_lag_15min")[3:], s[:-3]))
    roll = pd.DataFrame(s).rolling(3, min_periods=1).mean().to_numpy()
    chk.add("features", "rolling mean uses only t-2..t", eq(mat(f, "speed_roll_mean_15min")[2:], roll[2:]))
    chk.add("features", "target_speed_5min equals speed at t+1", eq(mat(t, "target_speed_5min")[:-1], s[1:]))
    chk.add("features", "target_speed_15min equals speed at t+3", eq(mat(t, "target_speed_15min")[:-3], s[3:]))
    chk.add("features", "target_speed_30min equals speed at t+6", eq(mat(t, "target_speed_30min")[:-6], s[6:]))
    last = tpf.read_row_group(tpf.num_row_groups - 1, columns=["timestamp", "target_speed_30min"]).to_pandas()
    tail = last[last["timestamp"] > last["timestamp"].max() - pd.Timedelta(minutes=30)]
    chk.add("features", "no targets beyond dataset end", bool(tail["target_speed_30min"].isna().all()))
    leak_cols = set(man["feature_columns"]) & set(man["excluded_simulator_internal_columns"] + man["target_columns"])
    chk.add("features", "no simulator-internal or target columns used as features", not leak_cols, sorted(leak_cols))
    # Split integrity.
    def ts(key: str) -> tuple[pd.Timestamp, pd.Timestamp]:
        return pd.Timestamp(man[key]["start"]), pd.Timestamp(man[key]["end"])

    tr, va, te = ts("train"), ts("validation"), ts("test")
    step = pd.Timedelta(minutes=man["interval_minutes"])
    horizon = man["max_horizon_intervals"] * step
    chk.add("features", "splits chronological and disjoint", tr[1] < va[0] <= va[1] < te[0] <= te[1])
    chk.add("features", "train targets do not reach validation", tr[1] + horizon < va[0], {"train_end": str(tr[1]), "val_start": str(va[0])})
    chk.add("features", "validation targets do not reach test", va[1] + horizon < te[0])
    return {"split": {k: man[k] for k in ("train", "validation", "test")}, "n_features": len(man["feature_columns"])}


def validate_scenarios(chk: Checks) -> dict:
    from scripts.generation.generate_scenarios import validate_scenario
    edges = pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "in_sim_subnetwork"])
    sim_ids = set(edges.loc[edges["in_sim_subnetwork"], "road_id"].astype(str))
    zone_ids = set(pd.read_parquet(SYNTHETIC / "demand_zones.parquet")["zone_id"])
    node_ids = set(pd.read_parquet(PROCESSED / "road_nodes.parquet")["node_id"].astype(int))
    files = sorted(SCENARIO_DIR.glob("S*.yaml"))
    chk.add("scenarios", "12 scenario files present", len(files) == 12, len(files))
    errors, required = [], ["scenario_id", "description", "initial_conditions", "seed", "days", "demand", "incident", "expected_behavior", "evaluation_metrics"]
    for fpath in files:
        s = yaml.safe_load(fpath.read_text(encoding="utf-8"))
        errors += [f"{fpath.name}: missing {k}" for k in required if k not in s]
        errors += validate_scenario(s, sim_ids, zone_ids, node_ids)
    chk.add("scenarios", "scenario fields complete and references valid", not errors, errors[:10])
    return {"n_scenarios": len(files)}


def write_report(chk: Checks, net: dict, traffic: dict, feats: dict) -> None:
    lines = ["# TransitIQ Phase 1 - Dataset Quality Report", "",
             "Generated by `python scripts/validation/validate_datasets.py`. All traffic values are **synthetic** (simulated); "
             "road geometry and attributes come from OpenStreetMap with documented estimates.", "",
             f"**Checks executed:** {len(chk.items)} | **passed:** {len(chk.items) - chk.n_failed} | **failed:** {chk.n_failed}", "",
             "| Group | Check | Result | Detail |", "|---|---|---|---|"]
    for i in chk.items:
        detail = str(i["detail"]) if i["detail"] is not None else ""
        lines.append(f"| {i['group']} | {i['check']} | {'PASS' if i['passed'] else '**FAIL**'} | {detail[:120]} |")
    if net:
        f, s = net["full_network"], net["simulation_subnetwork"]
        lines += ["", "## Road network", "",
                  f"- Full drive network: {f['n_intersections']} nodes, {f['n_directed_segments']} directed segments, {f['total_directed_length_km']} km directed length, {f['n_unique_road_names']} unique road names.",
                  f"- Missing OSM `maxspeed`: {f['missing_maxspeed_pct']} %; missing `lanes`: {f['missing_lanes_pct']} % (estimated from road class).",
                  f"- Strongly connected components: {f['strongly_connected_components']} (largest {f['largest_scc_nodes']} nodes; {f['nodes_outside_largest_scc']} nodes outside, kept and documented).",
                  f"- Simulation subnetwork: {s['n_directed_edges']} directed edges, {s['n_nodes']} nodes, {s['total_length_km']} km, strongly connected = {s['strongly_connected']}.",
                  "- Landmark coverage (distance to nearest simulation node): " + ", ".join(f"{k} {v['nearest_sim_node_m']} m" for k, v in net["landmark_coverage"].items()) + "."]
    if traffic:
        lines += ["", "## Synthetic traffic", "",
                  f"- Rows: {traffic['rows']:,}; columns: {traffic['columns']}.",
                  f"- Data quality flags: {traffic['data_quality_flags']}.",
                  f"- Missing value rates (%): {traffic['missing_value_rates_pct']}.",
                  f"- Max per-edge conservation error: {traffic['max_edge_conservation_error_veh']:.5f} veh; network balance error: {traffic['network_balance_max_abs_error_veh']:.4f} veh.",
                  f"- Diverted share: {traffic['diverted_share']:.4%}; incidents: {traffic['n_incidents']} {traffic['incidents_by_type']}.",
                  "", "Figures: `figures/hourly_profiles.png`, `figures/congestion_by_road_type.png`, `figures/incidents_and_load.png`."]
    if feats:
        lines += ["", "## ML split", "", *(f"- {k}: {v['start']} -> {v['end']} ({v['n_rows']:,} rows)" for k, v in feats["split"].items())]
    lines += ["", "## Known limitations", "",
              "- Traffic states are produced by a simplified aggregate queue model; they are internally consistent but not calibrated link by link to Dhaka observations.",
              "- Flow-weighted speeds on long links remain close to free-flow while queues concentrate at junction bottlenecks; DhaTraX-observed speeds (~11 km/h daytime median) are lower than simulated long-link speeds (see demand_calibration.json).",
              "- Model performance measured on this data reflects the simulation environment only."]
    (VALIDATION / "quality_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-determinism", action="store_true")
    parser.add_argument("--only", choices=["network", "traffic", "features", "scenarios"], nargs="*")
    args = parser.parse_args()
    cfg = load_config()
    chk = Checks()
    groups = set(args.only or ["network", "traffic", "features", "scenarios"])
    net = validate_network(cfg, chk) if "network" in groups else {}
    traffic = validate_traffic(cfg, chk, not args.skip_determinism) if "traffic" in groups else {}
    feats = validate_features(cfg, chk) if "features" in groups else {}
    if "scenarios" in groups:
        validate_scenarios(chk)
    write_report(chk, net, traffic, feats)
    LOG.info("Checks: %d, failed: %d", len(chk.items), chk.n_failed)
    sys.exit(1 if chk.n_failed else 0)


if __name__ == "__main__":
    main()
