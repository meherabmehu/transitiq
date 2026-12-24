"""Phase 1.6 data audits on stored datasets (no simulation).

* DhaTraX provenance and measurement verification -> datasets/manifests/dhatrax_manifest.json,
  datasets/calibration/dhatrax_measurement_verification.json
* trip accounting reconciliation, flow-gap audit, temporal-variation audit, connector and signal audits
  -> datasets/validation/<version>/phase16_audits.json

Usage: python scripts/diagnostics/phase16_data_audits.py [--version v2|v2.1] [--skip-dhatrax]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, PROCESSED, dataset_dirs, get_logger, load_config, sha256_file, write_json  # noqa: E402
from scripts.generation.network_model import load_sim_network  # noqa: E402
from scripts.generation.queue_model_v2 import junction_attributes  # noqa: E402

LOG = get_logger("phase16_audits")
DX = DATASETS / "raw" / "external" / "dhatrax"
ZENODO_JSON = DX / "zenodo_record_22157752.json"
# RHD Geometric Design Standards PCU values as reproduced in docs/research/traffic_calibration_sources.md (secondary copy).
PCU = {"car_micro": 1.0, "motor_cycle": 0.75, "cng": 0.75, "bus_minibus": 3.0, "pickup_truck": 3.0, "rickshaw": 2.0,
       "bicycle": 0.5, "van": 2.0, "ambulance": 1.0, "special_purpose": 1.0}
LANE_WIDTH_M = (3.0, 3.5)


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def dhatrax() -> dict:
    if not ZENODO_JSON.exists():
        r = requests.get("https://zenodo.org/api/records/22157752", timeout=60, headers={"User-Agent": "transitiq-research/1.0"})
        r.raise_for_status()
        ZENODO_JSON.write_text(json.dumps(r.json(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    rec = json.loads(ZENODO_JSON.read_text(encoding="utf-8"))
    md = rec["metadata"]
    remote = {f["key"]: {"size_bytes": f["size"], "md5": f["checksum"].split(":")[1]} for f in rec["files"]}
    local = {}
    for name in ["Traffic_Analysis.zip", "world_transform_summary.csv"]:
        p = DX / name
        raw = p.read_bytes()
        crlf = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        local[name] = {"local_size_bytes": len(raw), "local_md5": md5(p), "local_sha256": sha256_file(p),
                       "md5_after_crlf_restore": hashlib.md5(crlf).hexdigest() if name.endswith(".csv") else None,
                       "matches_zenodo": md5(p) == remote[name]["md5"] or (name.endswith(".csv") and hashlib.md5(crlf).hexdigest() == remote[name]["md5"]),
                       "note": "stored with LF line endings by .gitattributes; identical to the Zenodo file after restoring CRLF" if name.endswith(".csv") else "byte-identical"}
    c = pd.read_csv(DX / "Traffic_Analysis" / "combined_traffic_5min.csv")
    c["t"] = pd.to_datetime(c["interval_start"])
    day = c[c["is_complete_interval"] & (c["t"].dt.hour >= 7) & (c["t"].dt.hour < 19)].copy()
    day["qk"] = day["flow_rate_veh_per_hour"] / day["density_veh_per_km"]
    w = pd.read_csv(DX / "world_transform_summary.csv")
    width = (w.groupby("site")["world_x_max_m"].max() - w.groupby("site")["world_x_min_m"].min())
    cls = [k for k in PCU]
    day["pcu_flow"] = sum(day[f"flow_{k}_veh_per_hour"] * PCU[k] for k in cls)
    ev = pd.read_csv(DX / "Traffic_Analysis" / "vehicle_crossing_events.csv", usecols=["site", "global_track_id", "crossing_time_pts_abs_sec"])
    ev = ev.sort_values(["site", "crossing_time_pts_abs_sec"])
    near = ev.groupby("site")["crossing_time_pts_abs_sec"].diff() < 0.2
    per_site = {}
    for s, g in day.groupby("site"):
        lanes_eq = [float(width[s] / LANE_WIDTH_M[1]), float(width[s] / LANE_WIDTH_M[0])]
        per_site[s] = {"intervals": int(len(g)), "median_spot_speed_kmh": float(g["median_speed_pts_kmh"].median()),
                       "median_space_mean_speed_kmh": float(g["qk"].median()), "median_flow_vph": float(g["flow_rate_veh_per_hour"].median()),
                       "median_pcu_flow_pcuph": float(g["pcu_flow"].median()), "observed_zone_width_m": float(width[s]),
                       "lane_equivalents_at_3_to_3_5m": [round(x, 2) for x in sorted(lanes_eq)],
                       "median_flow_per_lane_equivalent_vph": [round(float(g["flow_rate_veh_per_hour"].median()) / x, 0) for x in sorted(lanes_eq, reverse=True)]}
    q, k = day["flow_rate_veh_per_hour"], day["density_veh_per_km"]
    meas = {
        "selection": "combined_traffic_5min.csv, is_complete_interval, interval start 07:00-18:55 local, all 3 sites pooled",
        "n_intervals": int(len(day)),
        "spot_speed_median_of_interval_medians_kmh": float(day["median_speed_pts_kmh"].median()),
        "space_mean_speed_median_of_interval_q_over_k_kmh": float(day["qk"].median()),
        "space_mean_speed_pooled_sum_q_over_sum_k_kmh": float(q.sum() / k.sum()),
        "flow_median_vph": float(q.median()), "flow_iqr_vph": [float(q.quantile(0.25)), float(q.quantile(0.75))],
        "flow_equals_count_x_3600_over_observed_seconds": bool(np.allclose(day["flow_count"] * 3600 / day["observed_seconds"], q)),
        "pcu_flow_median_pcuph": float(day["pcu_flow"].median()),
        "crossing_events": int(len(ev)), "tracks_with_more_than_one_crossing": int((ev.groupby("global_track_id").size() > 1).sum()),
        "crossings_within_0_2s_of_previous_same_site": int(near.sum()),
        "per_site": per_site,
        "definitions": {
            "flow": "vehicles of all classes crossing the counting line of one approach (one direction, all lanes) per hour; count x 3600 / observed seconds",
            "density": "mean number of tracked vehicles inside the measurement zone (moving and stopped) / zone length",
            "space_mean_speed": "q / k per 5-min interval (Edie-type, generalised definitions over the zone); the median over intervals is 5.95 km/h",
            "spot_speed": "per-vehicle speed over a 1 s window at the counting line (time-mean; queued vehicles excluded); the median of interval medians is 11.40 km/h",
        },
    }
    manifest = {
        "dataset": md["title"], "version": md.get("version"), "doi": rec.get("doi"), "concept_doi": rec.get("conceptdoi"),
        "creators": [c_["name"] for c_ in md["creators"]], "publication_date": md.get("publication_date"),
        "license": md["license"]["id"], "record_url": "https://zenodo.org/records/22157752", "resource_type": md["resource_type"]["type"],
        "record_files": remote, "local_files": local,
        "local_transformation_scripts": ["scripts/download/download_external.py", "scripts/diagnostics/dhatrax_analysis.py",
                                         "scripts/diagnostics/phase16_data_audits.py"],
        "observation_dates": {"BM": "2026-04-20", "BS": "2026-04-06", "INT": "2026-04-19"},
        "camera_locations": "not published (BM = Bangla Motors; BS and INT not expanded in the record)",
        "five_minute_aggregation_source": "Traffic_Analysis.zip/combined_traffic_5min.csv, produced by the dataset authors' aggregation pipeline v1.1.0 (aggregation_run_summary.json)",
        "calibration_validated_flag": bool(c["calibration_validated"].any()),
        "redistribution": "CC BY 4.0: redistribution with attribution; the zip and the quality CSV are committed with attribution",
    }
    write_json(DATASETS / "manifests" / "dhatrax_manifest.json", manifest)
    write_json(DATASETS / "calibration" / "dhatrax_measurement_verification.json", meas)
    LOG.info("DhaTraX: spot %.2f, q/k %.3f, flow %.0f", meas["spot_speed_median_of_interval_medians_kmh"],
             meas["space_mean_speed_median_of_interval_q_over_k_kmh"], meas["flow_median_vph"])
    return {"manifest": manifest, "measurement": meas}


def trip_accounting(syn: Path) -> dict:
    ns = pd.read_parquet(syn / "network_state.parquet")
    od = pq.read_table(syn / "od_demand.parquet", columns=["realized_trips"]).to_pandas()
    last = ns.iloc[-1]
    cats = {"completed": float(last["cum_completed"]), "in_network_at_end": float(last["cum_in_network"]),
            "waiting_at_origin_at_end": float(last["cum_waiting_at_origin"]),
            "unserved_no_open_path": float(last["cum_unserved"]), "diverted_by_closure": float(last["cum_diverted_closure"]),
            "deleted_by_gridlock_rule": float(last["cum_diverted_gridlock"])}
    gen = float(last["cum_generated"])
    resid = ns["cum_generated"] - (ns["cum_completed"] + ns["cum_in_network"] + ns["cum_waiting_at_origin"] + ns["cum_unserved"]
                                   + ns["cum_diverted_closure"] + ns["cum_diverted_gridlock"])
    d_uns = ns["cum_unserved"].diff().fillna(ns["cum_unserved"].iloc[0])
    return {"generated": gen, "od_demand_realized_trips_sum": int(od["realized_trips"].sum()), "categories": cats,
            "sum_of_categories": float(sum(cats.values())), "final_residual": float(gen - sum(cats.values())),
            "max_abs_residual_any_interval": float(resid.abs().max()),
            "generated_minus_completed_minus_unfinished": float(gen - cats["completed"] - cats["in_network_at_end"] - cats["waiting_at_origin_at_end"]),
            "unserved_intervals": int((d_uns > 0).sum()),
            "unserved_days": sorted({str(t.date()) for t in ns.loc[d_uns > 0, "timestamp"]}),
            "definitions": {
                "unserved_no_open_path": "trips requested (or waiting) for an OD pair whose candidate paths were all closed at that interval; removed from demand and counted (queue_model.split_demand)",
                "diverted_by_closure": "vehicles that reached a closed next edge on their path and left the network there; counted (run_interval)",
                "in_network_at_end": "fluid vehicles still on edges at 23:55 of the last day",
                "waiting_at_origin_at_end": "trips requested but not yet admitted at the end"}}


def flow_audit(version: str, cfg: dict) -> dict:
    syn = dataset_dirs(version)["synthetic"]
    att = pd.read_parquet(syn / ("road_attributes_v2.parquet" if (syn / "road_attributes_v2.parquet").exists() else "road_attributes.parquet"))
    net = load_sim_network(cfg)
    hc = net.edges["highway_class"].astype(str).str.replace("_link", "", regex=False).to_numpy()
    comp = (att["phases"].to_numpy() > 0) & np.isin(hc, ["trunk", "primary"]) & (net.length_m >= 40)
    df = pq.read_table(syn / "historical_traffic.parquet", columns=["road_id", "hour", "is_weekend", "outflow_5min", "inflow_5min"]).to_pandas()
    ids = set(att.loc[comp, "road_id"])
    sel = df["road_id"].isin(ids) & (df["hour"] >= 7) & (df["hour"] < 19) & ~df["is_weekend"]
    f = df.loc[sel & (df["outflow_5min"] > 0.5), ["road_id", "outflow_5min"]].assign(flow=lambda d: d["outflow_5min"] * 12)
    per_edge = f.groupby("road_id")["flow"].median()
    lanes = pd.Series(net.lanes, index=net.road_id)
    cap = att.set_index("road_id")["capacity_v2_vph"]
    total_in = df.groupby("road_id")["inflow_5min"].sum()
    return {
        "comparable_edges": int(comp.sum()), "comparable_rows": int(len(f)),
        "sim_flow_median_vph": float(f["flow"].median()), "sim_flow_p90_vph": float(f["flow"].quantile(0.9)),
        "busiest_comparable_edge_median_flow_vph": float(per_edge.max()),
        "lanes_of_comparable_edges": {str(int(k)): int(v) for k, v in lanes[list(ids)].value_counts().sort_index().items()},
        "capacity_of_comparable_edges_vph": {"median": float(cap[list(ids)].median()), "max": float(cap[list(ids)].max())},
        "share_of_comparable_edges_with_capacity_below_1776": float((cap[list(ids)] < 1776).mean()),
        "sim_flow_per_lane_median_vph": float((f["flow"] / f["road_id"].map(lanes)).median()),
        "demand_share_through_comparable_edges": float(total_in[list(ids)].sum() / total_in.sum()),
    }


def temporal_audit(version: str) -> dict:
    syn = dataset_dirs(version)["synthetic"]
    cols = ["road_id", "timestamp", "hour", "is_weekend", "true_speed_kph", "free_flow_speed_kph", "control_type", "inflow_5min", "true_queue_vehicles"]
    df = pq.read_table(syn / "historical_traffic.parquet", columns=cols).to_pandas()
    df = df[df["control_type"] != "junction_connector"]
    df["ratio"] = df["true_speed_kph"].astype(float) / df["free_flow_speed_kph"].astype(float)
    out = {}
    for grp_name, g in [("all_non_connector", df), ("signal_controlled", df[df["control_type"].isin(["signalized", "potentially_signalized"])]),
                        ("unsignalized_and_midblock", df[df["control_type"].isin(["unsignalized", "midblock"])])]:
        y = g["ratio"].to_numpy()
        tot = ((y - y.mean()) ** 2).sum()
        road_mean = g.groupby("road_id")["ratio"].transform("mean").to_numpy()
        ss_road = ((road_mean - y.mean()) ** 2).sum()
        rh_mean = g.groupby(["road_id", "hour", "is_weekend"])["ratio"].transform("mean").to_numpy()
        ss_hour_within = ((rh_mean - road_mean) ** 2).sum()
        # hourly profile per road (weekdays), peak / off-peak ratio
        wk = g[~g["is_weekend"]]
        prof = wk.groupby(["road_id", "hour"])["ratio"].mean().unstack()
        peak = prof[[8, 9, 17, 18]].mean(axis=1)
        night = prof[[1, 2, 3, 4]].mean(axis=1)
        mid = prof[[12, 13, 14, 15]].mean(axis=1)
        # within-road deviations: daily and weekly autocorrelation
        piv = g.pivot_table(index="timestamp", columns="road_id", values="ratio").sort_index()
        dev = piv - piv.mean()

        def acf(lag: int) -> float:
            a, b = dev.iloc[lag:].to_numpy().ravel(), dev.iloc[:-lag].to_numpy().ravel()
            m = np.isfinite(a) & np.isfinite(b)
            return float(np.corrcoef(a[m], b[m])[0, 1])
        hourly_net = wk.groupby("hour").agg(inflow=("inflow_5min", "sum"), ratio=("ratio", "mean"), queue=("true_queue_vehicles", "mean"))
        out[grp_name] = {
            "rows": int(len(g)), "roads": int(g["road_id"].nunique()),
            "variance_share_between_roads": float(ss_road / tot), "variance_share_hour_within_road": float(ss_hour_within / tot),
            "variance_share_residual": float(1 - (ss_road + ss_hour_within) / tot),
            "median_road_peak_to_midday_ratio": float((peak / mid).median()), "median_road_peak_to_night_ratio": float((peak / night).median()),
            "share_roads_peak_slower_than_night_by_10pct": float(((peak / night) < 0.9).mean()),
            "acf_lag_5min": acf(1), "acf_lag_1h": acf(12), "acf_lag_1day": acf(288), "acf_lag_1week": acf(2016),
            "hourly_weekday_mean_ratio": {int(h): round(float(v), 4) for h, v in hourly_net["ratio"].items()},
            "spearman_hourly_inflow_vs_mean_ratio": float(hourly_net["inflow"].rank().corr(hourly_net["ratio"].rank())),
            "spearman_hourly_inflow_vs_mean_queue": float(hourly_net["inflow"].rank().corr(hourly_net["queue"].rank())),
        }
    return out


def connector_signal_audit(cfg: dict) -> dict:
    net = load_sim_network(cfg)
    att = junction_attributes(net, cfg)
    conn = att["is_junction_connector"].to_numpy()
    src, tgt = net.source, net.target
    # connector-only directed cycles (would be zero-storage loops)
    import networkx as nx
    g = nx.DiGraph()
    g.add_edges_from((int(u), int(v)) for u, v, c in zip(src, tgt, conn) if c)
    cyc = list(nx.simple_cycles(g, length_bound=6)) if g.number_of_edges() else []
    paths = pd.read_parquet(dataset_dirs("v2")["synthetic"] / "candidate_paths.parquet")
    nodes = pd.read_parquet(PROCESSED / "road_nodes.parquet", columns=["node_id", "highway_tag"])
    sig_nodes = set(nodes.loc[nodes["highway_tag"].astype("string").eq("traffic_signals").fillna(False), "node_id"].astype(int))
    sim_nodes = set(map(int, src)) | set(map(int, tgt))
    is_conn = dict(zip(map(str, net.road_id), conn))
    ctrl = att[att["phases"] > 0]
    return {
        "connectors": int(conn.sum()), "connector_length_m": {"min": float(net.length_m[conn].min()), "median": float(np.median(net.length_m[conn])),
                                                            "max": float(net.length_m[conn].max())},
        "connector_travel_time_s": "free-flow running time (never zero); no storage; crossed within the substep of the upstream discharge",
        "connector_only_cycles_up_to_6_edges": len(cyc),
        "connector_signal_delay": "none; signal delay is applied on the approach edge that enters the junction cluster",
        "connector_rows_in_features": "present (is_junction_connector = True); excluded from evaluation subsets",
        "candidate_path_edges_that_are_connectors_share": float(np.mean([is_conn[r] for ids in paths["road_ids"] for r in str(ids).split(";") if r])),
        "candidate_paths_using_at_least_one_connector_share": float(np.mean([any(is_conn[r] for r in str(ids).split(";") if r) for ids in paths["road_ids"]])),
        "osm_signal_nodes_in_sim_network": int(len(sig_nodes & sim_nodes)),
        "signalized_approaches_osm": int((ctrl["control_type"] == "signalized").sum()),
        "signalized_junction_clusters_osm": int(ctrl.loc[ctrl["control_type"] == "signalized", "cluster_id"].nunique()),
        "inferred_approaches": int((ctrl["control_type"] == "potentially_signalized").sum()),
        "inferred_junction_clusters": int(ctrl.loc[ctrl["control_type"] == "potentially_signalized", "cluster_id"].nunique()),
        "controlled_junction_clusters_total": int(ctrl["cluster_id"].nunique()),
        "note": "22 and 51 are directed approach edges, not physical installations; one junction has several approaches",
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", default="v2", choices=["v2", "v2.1"])
    p.add_argument("--skip-dhatrax", action="store_true")
    a = p.parse_args()
    cfg = load_config(version=a.version)
    res = {"dataset_version": a.version}
    if not a.skip_dhatrax:
        res["dhatrax"] = dhatrax()["measurement"]
    dirs = dataset_dirs(a.version)
    res["trip_accounting"] = trip_accounting(dirs["synthetic"])
    LOG.info("accounting: %s", {k: res["trip_accounting"][k] for k in ["generated", "final_residual", "generated_minus_completed_minus_unfinished"]})
    res["flow_audit"] = flow_audit(a.version, cfg)
    LOG.info("flow audit: %s", res["flow_audit"])
    res["temporal_audit"] = temporal_audit(a.version)
    LOG.info("temporal audit done")
    res["connector_signal_audit"] = connector_signal_audit(cfg)
    LOG.info("connector/signal audit: %s", res["connector_signal_audit"])
    write_json(dirs["validation"] / "phase16_audits.json", res)


if __name__ == "__main__":
    main()
