"""Create the twelve TransitIQ scenario configurations and smoke-test them.

Scenario files are written to simulation/scenarios/SXX_<name>.yaml. Affected
roads are selected from the real simulation subnetwork: the most heavily used
long edges according to the historical synthetic traffic (or candidate path
usage when the traffic dataset is absent). Every referenced road_id and zone_id
is validated against the processed datasets.

``--smoke-run`` runs the data generator for one day per generator-level
scenario (S01-S08) with the scenario overrides applied and stores small
samples plus simulator-state summaries. These are feasibility checks of the
scenario definitions under the *baseline* (uncoordinated logit) route choice
only - they are NOT evaluations of TransitIQ routing strategies.
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import PROCESSED, SAMPLES, SCENARIO_DIR, SYNTHETIC, VALIDATION, ensure_dirs, get_logger, load_config, write_json  # noqa: E402

LOG = get_logger("scenarios")


class NoAliasDumper(yaml.SafeDumper):
    """Write repeated objects in full instead of YAML anchors/aliases (readability)."""

    def ignore_aliases(self, data):  # noqa: D401, ANN001
        return True
WEEKDAY = "2026-08-31"  # Monday in the synthetic calendar
COMMON_METRICS = ["total_system_travel_time_veh_h", "average_travel_time_min", "p95_travel_time_min",
                  "max_queue_vehicles", "completed_trips", "unfinished_trips", "throughput_veh_per_h"]


def rank_edges(cfg: dict) -> pd.DataFrame:
    edges = pd.read_parquet(PROCESSED / "road_edges.parquet")
    sim = edges[edges["in_sim_subnetwork"]].copy()
    hist = SYNTHETIC / "historical_traffic.parquet"
    if hist.exists():
        h = pd.read_parquet(hist, columns=["road_id", "hour", "outflow_5min", "is_weekend"],
                            filters=[("is_weekend", "==", False), ("hour", ">=", 8), ("hour", "<", 11)])
        usage = h.groupby("road_id")["outflow_5min"].mean() * 12
        sim["usage"] = sim["road_id"].map(usage).fillna(0.0)
        sim["usage_source"] = "historical_traffic weekday 08-11 mean flow (veh/h)"
    else:
        paths = pd.read_parquet(SYNTHETIC / "candidate_paths.parquet")
        counts = paths[paths["rank"] == 0]["road_ids"].str.split(";").explode().value_counts()
        sim["usage"] = sim["road_id"].map(counts).fillna(0.0)
        sim["usage_source"] = "number of OD shortest paths using the edge"
    return sim


def closure_keeps_connectivity(sim: pd.DataFrame, road_id: str) -> bool:
    G = nx.MultiDiGraph()
    rest = sim[sim["road_id"] != road_id]
    G.add_edges_from(zip(rest["source_node"], rest["target_node"]))
    nodes = set(sim["source_node"]) | set(sim["target_node"])
    return G.number_of_nodes() == len(nodes) and nx.is_strongly_connected(G)


def name_of(row: pd.Series) -> str:
    return str(row["road_name"]) if pd.notna(row["road_name"]) else f"unnamed {row['highway_class']}"


def build_scenarios(cfg: dict, seed: int) -> list[dict]:
    sim = rank_edges(cfg)
    long_major = sim[(sim["length_m"] >= 150) & sim["highway_class"].isin(["trunk", "primary"])].sort_values("usage", ascending=False)
    accident = long_major.iloc[0]
    closure = next(r for _, r in long_major.iloc[1:].iterrows()
                   if closure_keeps_connectivity(sim, r["road_id"]) and r["road_name"] != accident["road_name"])
    zones = pd.read_parquet(SYNTHETIC / "demand_zones.parquet")
    internal = zones[zones["zone_type"] == "internal"]
    commercial = internal.sort_values("attraction_weight", ascending=False)["zone_id"].head(3).tolist()
    residential = internal.sort_values("production_weight", ascending=False)["zone_id"].iloc[0]
    top_edges = sim.sort_values("usage", ascending=False)["road_id"].head(10).tolist()

    # Emergency request: hospital POI nearest to a simulation node -> farthest gateway.
    import geopandas as gpd
    pois = gpd.read_file(Path(PROCESSED).parent / "raw" / "osm" / "dhaka_landuse_pois.geojson")
    hosp = pois[pois.get("amenity", pd.Series(dtype=str)).astype(str) == "hospital"]
    nodes = pd.read_parquet(PROCESSED / "road_nodes.parquet")
    simn = nodes[nodes["in_sim_subnetwork"]]
    if len(hosp):
        hx, hy = hosp.geometry.x.to_numpy(), hosp.geometry.y.to_numpy()
        d = (simn["lon"].to_numpy()[:, None] - hx) ** 2 + (simn["lat"].to_numpy()[:, None] - hy) ** 2
        i_node, i_h = np.unravel_index(np.argmin(d), d.shape)
        dest_node = int(simn["node_id"].iloc[i_node])
        hosp_name = str(hosp.iloc[i_h].get("name")) if pd.notna(hosp.iloc[i_h].get("name")) else "hospital (OSM, unnamed)"
    else:
        dest_node, hosp_name = int(simn["node_id"].iloc[0]), "fallback node (no hospital POI)"
    gw = zones[zones["zone_type"] == "gateway"]
    dlat = nodes.set_index("node_id").loc[dest_node, ["lat", "lon"]].to_numpy()
    far_gw = gw.iloc[np.argmax((gw["lat"] - dlat[0]) ** 2 + (gw["lon"] - dlat[1]) ** 2)]

    base = {"seed": seed, "start_date": WEEKDAY, "days": 1, "interval_minutes": cfg["simulation"]["interval_minutes"],
            "initial_conditions": "Empty network at 00:00 local time; demand follows the configured weekday profile (natural warm-up during low night demand).",
            "status": "configuration_validated"}

    def scen(sid, name, desc, overrides, incident, expected, metrics, extra=None, level="generator"):
        s = {"scenario_id": sid, "name": name, "description": desc, "scenario_level": level, **copy.deepcopy(base),
             "demand": {"demand_multiplier": overrides.get("demand_multiplier", 1.0), "zone_events": overrides.get("zone_events", [])},
             "incident": incident, "generator_overrides": overrides, "expected_behavior": expected,
             "evaluation_metrics": COMMON_METRICS + metrics}
        if extra:
            s.update(extra)
        return s

    no_inc = {"type": None, "start": None, "end": None, "road_ids": [], "capacity_multiplier": 1.0}
    calm = {"disable_random_incidents": True, "disable_random_rain": True, "disable_random_demand_events": True}
    acc_inc = {"type": "major_accident", "start": "08:30", "end": "09:30", "road_ids": [accident["road_id"]],
               "road_names": [name_of(accident)], "capacity_multiplier": 0.3}
    clo_inc = {"type": "road_closure", "start": "08:00", "end": "11:00", "road_ids": [closure["road_id"]],
               "road_names": [name_of(closure)], "capacity_multiplier": 0.0}
    scenarios = [
        scen("S01_normal_traffic", "Normal traffic", "Moderate demand (70 % of the calibrated weekday level), no incidents, dry weather.",
             {**calm, "demand_multiplier": 0.7}, no_inc,
             ["Few or no persistent queues", "Speeds close to free-flow on most edges"], []),
        scen("S02_morning_rush", "Morning rush hour", f"Weekday demand with extra attraction (x1.5) to commercial zones {commercial} during 08:00-11:00.",
             {**calm, "zone_events": [{"type": "special_event", "zone_id": z, "start": "08:00", "end": "11:00", "multiplier": 1.5} for z in commercial]},
             no_inc, ["Queues build on approaches to commercial zones during 08:00-11:00", "Queues dissipate after the peak"], ["peak_hour_mean_speed_kph"]),
        scen("S03_evening_rush", "Evening rush hour", f"Reverse-direction demand: extra production (x1.5) from commercial zones {commercial} during 16:00-20:00.",
             {**calm, "zone_events": [{"type": "demand_surge", "zone_id": z, "start": "16:00", "end": "20:00", "multiplier": 1.5} for z in commercial]},
             no_inc, ["Outbound queues from commercial zones during 16:00-20:00"], ["peak_hour_mean_speed_kph"]),
        scen("S04_road_accident", "Road accident", f"Major accident on {name_of(accident)} reduces capacity to 30 % for one hour in the morning peak.",
             {**calm, "forced_incidents": [acc_inc]}, acc_inc,
             ["Queue grows upstream of the accident edge", "Some traffic shifts to alternative paths after the information lag"],
             ["queue_on_affected_edge_vehicles", "delay_on_affected_corridor_min"]),
        scen("S05_road_closure", "Complete road closure", f"{name_of(closure)} is closed for three hours (08:00-11:00).",
             {**calm, "forced_incidents": [clo_inc]}, clo_inc,
             ["No new vehicles enter the closed edge", "Vehicles reroute or divert; closure-related diversions are counted"],
             ["inflow_to_closed_edge_vehicles", "diverted_trips"]),
        scen("S06_heavy_rainfall", "Heavy rainfall", "Heavy rain (15 mm/h) 07:30-10:30: capacity x0.86 and free-flow speed x0.90 (HCM-based assumption).",
             {**calm, "forced_rain": [{"start": "07:30", "end": "10:30", "intensity_mm_h": 15.0}]},
             {**no_inc, "type": "weather", "start": "07:30", "end": "10:30", "capacity_multiplier": 0.86},
             ["Lower speeds network-wide during rain", "Longer queue dissipation after the peak"], ["rain_period_mean_speed_kph"]),
        scen("S07_demand_surge", "Sudden demand surge", f"Trips produced by zone {residential} triple (x3.0) during 17:00-18:30.",
             {**calm, "zone_events": [{"type": "demand_surge", "zone_id": residential, "start": "17:00", "end": "18:30", "multiplier": 3.0}]},
             no_inc, ["Local queues on edges leaving the surge zone"], ["queue_near_surge_zone_vehicles"]),
        scen("S08_missing_observations", "Missing traffic observations",
             "20 % random missing sensor readings plus systematic loss of the 10 busiest edges' sensors during 08:00-10:00.",
             {**calm, "config_overrides": {"observation": {"random_missing_rate": 0.2}},
              "systematic_outage": {"road_ids": top_edges, "start": "08:00", "end": "10:00"}},
             no_inc, ["Feature pipeline and predictors must fall back to history / neighbours"], ["prediction_mae_with_missing", "share_imputed"]),
        scen("S09_delayed_information", "Delayed information",
             "Routing strategies receive traffic observations that are 15 minutes (3 intervals) old.",
             calm, no_inc, ["Recommendations based on stale data; risk of overreaction"], ["recommendation_regret_min"],
             {"strategy_parameters": {"information_delay_intervals": [0, 1, 3, 6]}}, level="strategy_evaluation"),
        scen("S10_prediction_error", "Prediction error",
             "Controlled multiplicative noise added to predicted edge travel times before routing.",
             calm, no_inc, ["Route quality degrades with growing prediction error"], ["prediction_mae", "recommendation_regret_min"],
             {"strategy_parameters": {"relative_error_levels": [0.0, 0.1, 0.2, 0.3], "error_distribution": "lognormal, mean-preserving"}},
             level="strategy_evaluation"),
        scen("S11_partial_adoption", "Partial adoption",
             "Share of drivers following TransitIQ recommendations; the rest use the baseline logit route choice.",
             calm, no_inc, ["Benefits change non-linearly with compliance"], ["system_travel_time_by_adoption"],
             {"strategy_parameters": {"compliance_levels": [0.0, 0.25, 0.5, 0.75, 1.0]}}, level="strategy_evaluation"),
        scen("S12_emergency_vehicle", "Emergency vehicle",
             f"Emergency trip from gateway {far_gw['zone_id']} to node {dest_node} near {hosp_name} requested at 09:00 (future priority-routing experiments).",
             calm, no_inc, ["Emergency route avoids queued edges; fallback to shortest feasible path"], ["emergency_travel_time_min"],
             {"strategy_parameters": {"request_time": "09:00", "origin_node": int(str(far_gw["loading_nodes"]).split(";")[0]),
                                      "destination_node": dest_node, "destination_poi": hosp_name}}, level="strategy_evaluation"),
    ]
    for s in scenarios:
        s["selection_basis"] = {"edge_usage_source": sim["usage_source"].iloc[0]}
    return scenarios


def validate_scenario(s: dict, sim_ids: set[str], zone_ids: set[str], node_ids: set[int]) -> list[str]:
    errors = []
    for rid in s["incident"].get("road_ids", []):
        if rid not in sim_ids:
            errors.append(f"{s['scenario_id']}: unknown road_id {rid}")
    ov = s["generator_overrides"]
    for fi in ov.get("forced_incidents", []):
        errors += [f"{s['scenario_id']}: unknown road_id {r}" for r in fi["road_ids"] if r not in sim_ids]
    for ze in ov.get("zone_events", []):
        if ze["zone_id"] not in zone_ids:
            errors.append(f"{s['scenario_id']}: unknown zone_id {ze['zone_id']}")
    errors += [f"{s['scenario_id']}: unknown road_id {r}" for r in ov.get("systematic_outage", {}).get("road_ids", []) if r not in sim_ids]
    sp_ = s.get("strategy_parameters", {})
    for key in ("origin_node", "destination_node"):
        if key in sp_ and sp_[key] not in node_ids:
            errors.append(f"{s['scenario_id']}: unknown {key} {sp_[key]}")
    return errors


def smoke_run(s: dict, cfg: dict) -> dict:
    from scripts.generation.generate_traffic import run
    c = copy.deepcopy(cfg)
    ov = copy.deepcopy(s["generator_overrides"])
    for section, vals in ov.pop("config_overrides", {}).items():
        c[section].update(vals)
    outage = ov.pop("systematic_outage", None)
    c["scenario"] = ov
    c["simulation"]["start_date"] = s["start_date"]
    out = run(s["seed"], 1, s["interval_minutes"], Path("."), c, scenario_id=s["scenario_id"], write_outputs=False)
    df = out["last_day"]
    if outage:
        hhmm = lambda t: int(t[:2]) * 60 + int(t[3:])  # noqa: E731
        mins = df["hour"].astype(int) * 60 + df["minute"].astype(int)
        m = df["road_id"].isin(outage["road_ids"]) & (mins >= hhmm(outage["start"])) & (mins < hhmm(outage["end"]))
        for col in ["vehicle_count_5min", "flow_vph", "avg_speed_kph", "travel_time_sec", "volume_capacity_ratio", "queue_length_vehicles", "congestion_level"]:
            df.loc[m, col] = pd.NA if str(df[col].dtype) in ("Int32", "Int8") else np.nan
        df.loc[m, "data_quality_flag"] = "sensor_outage"
    fc = out["final_counters"]
    focus = s["incident"].get("road_ids") or []
    sample = df[df["road_id"].isin(focus)] if focus else df[df["hour"].between(8, 9)].head(2000)
    ensure_dirs(SAMPLES / "scenarios")
    sample.to_csv(SAMPLES / "scenarios" / f"{s['scenario_id']}_sample.csv", index=False, lineterminator="\n")
    peak = df[df["is_peak_hour"]]
    summary = {
        "scenario_id": s["scenario_id"],
        "route_choice": "baseline logit + habitual (data generator), not a TransitIQ strategy",
        "trips_generated": fc["cum_generated"], "trips_completed": fc["cum_completed"],
        "diverted_closure": fc["cum_diverted_closure"], "diverted_gridlock": fc["cum_diverted_gridlock"],
        "waiting_at_end": fc["cum_waiting_at_origin"], "in_network_at_end": fc["cum_in_network"],
        "peak_mean_observed_speed_kph": float(peak["avg_speed_kph"].mean()),
        "peak_total_true_queue_vehicles_mean": float(peak.groupby("timestamp")["true_queue_vehicles"].sum().mean()),
        "max_edge_queue_vehicles": float(df["true_queue_vehicles"].max()),
        "missing_observation_share": float((df["data_quality_flag"].isin(["missing_random", "sensor_outage"])).mean()),
    }
    if focus:
        f = df[df["road_id"].isin(focus)]
        summary["affected_edge_max_queue_vehicles"] = float(f["true_queue_vehicles"].max())
        summary["affected_edge_inflow_while_closed"] = float(f.loc[f["road_closed"], "inflow_5min"].sum())
    return summary


def main() -> None:
    cfg = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=cfg["project"]["default_seed"])
    parser.add_argument("--smoke-run", action="store_true", help="run S01-S08 for one day each (no files except samples)")
    args = parser.parse_args()
    scenarios = build_scenarios(cfg, args.seed)
    edges = pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "in_sim_subnetwork"])
    sim_ids = set(edges.loc[edges["in_sim_subnetwork"], "road_id"].astype(str))
    zone_ids = set(pd.read_parquet(SYNTHETIC / "demand_zones.parquet")["zone_id"])
    node_ids = set(pd.read_parquet(PROCESSED / "road_nodes.parquet")["node_id"].astype(int))
    errors = [e for s in scenarios for e in validate_scenario(s, sim_ids, zone_ids, node_ids)]
    if errors:
        raise ValueError("Invalid scenario references: " + "; ".join(errors))
    ensure_dirs(SCENARIO_DIR)
    smoke = []
    for s in scenarios:
        if args.smoke_run and s["scenario_level"] == "generator":
            LOG.info("Smoke run %s", s["scenario_id"])
            smoke.append(smoke_run(s, cfg))
            s["status"] = "configuration_validated; generator_smoke_run_completed"
        with (SCENARIO_DIR / f"{s['scenario_id']}.yaml").open("w", encoding="utf-8") as fh:
            yaml.dump(s, fh, Dumper=NoAliasDumper, sort_keys=False, allow_unicode=True)
    if smoke:
        write_json(VALIDATION / "scenario_smoke_runs.json", {
            "note": "One-day generator runs with scenario overrides under baseline (uncoordinated) route choice. "
                    "Feasibility checks only - not results of TransitIQ routing strategies.",
            "runs": smoke})
    LOG.info("Wrote %d scenario files to %s", len(scenarios), SCENARIO_DIR)


if __name__ == "__main__":
    main()
