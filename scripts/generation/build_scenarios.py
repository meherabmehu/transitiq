"""Phase 1.6 scenario datasets (compact, reproducible templates; no 30-day dataset per scenario).

Outputs
  datasets/supplementary/emergency_vehicle_profiles.json  simulation-only vehicle classes (not operating policy)
  datasets/supplementary/emergency_requests.parquet       synthetic requests (no patient data; hospital availability not implied)
  datasets/scenarios/incident_library.parquet              incident templates on geometry-compatible roads
  datasets/scenarios/peak_hour_profiles.json               demand profiles (hourly multipliers + directional bias)
  datasets/scenarios/diversion_scenarios.parquet           controlled diversions between connected alternative routes
  datasets/scenarios/adoption_profiles.json                stable anonymous adoption assignment, 0-100 %
  datasets/scenarios/signal_plans.json                     simulation-only signal timing configurations
  datasets/scenarios/sensor_failure_profiles.json          observation failure templates (ground truth kept separately)
  datasets/scenarios/weather_profiles.json                 rain / flooding templates informed by Open-Meteo distributions
  datasets/scenarios/special_events.json                   hypothetical demand events on real zones
  datasets/scenarios/network_impact_pairs.parquet          reference / intervention pairs (identical demand, seed, incidents)
  datasets/scenarios/emergency_priority_pairs.parquet      matched normal / priority comparison configurations
  datasets/scenarios/result_schemas.json                   empty schemas for future results (no values)
  datasets/scenarios/scenario_catalog.json                 S01-S20

Requires datasets/supplementary/* (build_supplementary.py) and datasets/derived/* (build_derived_network.py).
Usage: python scripts/generation/build_scenarios.py [--seed 42]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, dataset_dirs, get_logger, load_config, read_json, write_json  # noqa: E402
from scripts.generation.network_model import load_sim_network  # noqa: E402
from scripts.generation.queue_model_v2 import junction_attributes  # noqa: E402

LOG = get_logger("scenarios")
SUP, DER, SCN = DATASETS / "supplementary", DATASETS / "derived", DATASETS / "scenarios"
TEST_DAYS = pd.date_range("2026-09-26", "2026-09-30", tz="Asia/Dhaka")  # emergency requests fall in the held-out test period
PERIOD_HOURS = {"morning_peak": (8, 11), "evening_peak": (16, 20), "daytime_normal": (11, 16), "night": (0, 5)}
ASSUMED = "experimental assumption (documented in docs/scenario_catalog.md)"


# ---------------------------------------------------------------------------------------------------------------------
def vehicle_profiles() -> dict:
    common = {"source_type": "simulation_only_assumption", "not_operating_policy": True}
    return {"note": "Simulation-only parameters for a tracked probe in an aggregate fluid model. Not real Dhaka emergency operating rules.",
            "profiles": [
                {"vehicle_class": "ambulance", "simulation_profile": "passive_probe_and_priority_candidate", "priority_eligibility": True,
                 "road_access_profile": "all motor-vehicle edges of the simulation network; closed edges excluded",
                 "effective_vehicle_size_pcu": 1.0, "speed_assumption": "edge travel time of the traffic state (passive); "
                 "free-flow speed upper bound under hypothetical priority", "signal_priority_eligibility": True, **common},
                {"vehicle_class": "fire_service", "simulation_profile": "passive_probe_and_priority_candidate", "priority_eligibility": True,
                 "road_access_profile": "trunk / primary / secondary / tertiary edges only (large vehicle; assumption)",
                 "effective_vehicle_size_pcu": 3.0, "speed_assumption": "edge travel time; no speed advantage in queues", "signal_priority_eligibility": True, **common},
                {"vehicle_class": "rescue_vehicle", "simulation_profile": "passive_probe", "priority_eligibility": True,
                 "road_access_profile": "all motor-vehicle edges of the simulation network", "effective_vehicle_size_pcu": 2.0,
                 "speed_assumption": "edge travel time of the traffic state", "signal_priority_eligibility": False, **common}]}


def graph(net, allowed: np.ndarray | None = None) -> nx.DiGraph:
    g = nx.DiGraph()
    for i, (u, v) in enumerate(zip(net.source, net.target)):
        if allowed is not None and not allowed[i]:
            continue
        u, v = int(u), int(v)
        if not g.has_edge(u, v) or g[u][v]["tff"] > float(net.tff_s[i]):
            g.add_edge(u, v, tff=float(net.tff_s[i]), idx=i)
    return g


def route(g: nx.DiGraph, a: int, b: int) -> tuple[float | None, list[int]]:
    try:
        t, nodes = nx.single_source_dijkstra(g, a, b, weight="tff")
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None, []
    return float(t), [g[x][y]["idx"] for x, y in zip(nodes[:-1], nodes[1:])]


def emergency_requests(net, att, zones, hosp, emerg, rng, n: int = 2000) -> pd.DataFrame:
    rid = np.asarray(net.road_id, str)
    g = graph(net)
    big = np.isin(net.edges["highway_class"].astype(str).str.replace("_link", "", regex=False).to_numpy(), ["trunk", "primary", "secondary", "tertiary"])
    g_fire = graph(net, big)
    eligible_inc = (~att["is_junction_connector"].to_numpy()) & (net.length_m >= 40)
    h = hosp[hosp["network_accessible"]].reset_index(drop=True)
    h_nodes = h["access_sim_node"].astype(int).to_numpy()
    h_node_set = set(h_nodes.tolist())
    fire = emerg[(emerg["facility_type"] == "fire_station") & emerg["network_accessible"]].reset_index(drop=True)
    zw = zones["production_weight"].to_numpy(float)
    zw = zw / zw.sum()
    load_nodes = [[int(x) for x in s.split(";")] for s in zones["loading_nodes"]]
    classes = rng.choice(["ambulance", "fire_service", "rescue_vehicle"], size=n, p=[0.75, 0.15, 0.10])
    scen = rng.choice(["normal", "existing_accident", "partial_closure", "complete_closure", "heavy_rain", "hospital_access_disruption",
                       "unreachable_destination"], size=n, p=[0.35, 0.15, 0.10, 0.10, 0.12, 0.12, 0.06])
    periods = rng.choice(list(PERIOD_HOURS), size=n, p=[0.3, 0.3, 0.25, 0.15])
    modes = np.array(["normal_routing", "emergency_aware_routing", "signal_priority_corridor_hypothetical"])[np.arange(n) % 3]
    rows = []
    for i in range(n):
        vc, sc, per = classes[i], scen[i], periods[i]
        day = TEST_DAYS[rng.integers(len(TEST_DAYS))]
        h0, h1 = PERIOD_HOURS[per]
        ts = day + pd.Timedelta(minutes=int(rng.integers(h0 * 60, h1 * 60)))
        gg = g_fire if vc == "fire_service" else g
        if vc == "ambulance":
            # the patient is not at a hospital: draw a zone by production weight, then one of its loading nodes that is not a
            # hospital access node (13 of 75 loading nodes are; zones whose loading nodes all are get redrawn)
            while True:
                z = rng.choice(len(zones), p=zw)
                cand_o = [x for x in load_nodes[z] if x not in h_node_set]
                if cand_o:
                    origin = int(rng.choice(cand_o))
                    break
            times = [(route(gg, origin, int(hn))[0], k) for k, hn in enumerate(h_nodes)]
            times = sorted((t, k) for t, k in times if t is not None)
            if not times:
                continue
            k = times[0][1] if sc != "unreachable_destination" else times[min(len(times) - 1, int(rng.integers(0, min(5, len(times)))))][1]
            dest_fac, dest_node = h.at[k, "hospital_id"], int(h_nodes[k])
            dest_sel = "fastest free-flow network time among network-accessible OSM hospitals (not service availability)"
        else:
            fs = fire.iloc[int(rng.integers(len(fire)))] if len(fire) else None
            origin = int(fs["egress_sim_node"]) if fs is not None else int(rng.choice(load_nodes[rng.choice(len(zones), p=zw)]))
            dest_node = origin
            while dest_node == origin:  # the incident location differs from the station
                z = rng.choice(len(zones), p=zw)
                dest_node = int(rng.choice(load_nodes[z]))
            dest_fac = None
            dest_sel = "synthetic incident location at a zone loading node"
        t0, path = route(gg, origin, dest_node)
        closed_edges, cap_edges, cap_mult = [], [], None
        if sc in ("existing_accident", "partial_closure", "complete_closure") and path:
            cand = [e for e in path if eligible_inc[e]]
            if cand:
                e = int(rng.choice(cand))
                if sc == "complete_closure":
                    closed_edges = [e]
                else:
                    cap_edges, cap_mult = [e], (0.3 if sc == "existing_accident" else 0.5)
        if sc == "hospital_access_disruption" and path:
            closed_edges = [path[-1]]  # the last approach edge into the destination node
        if sc == "unreachable_destination":
            closed_edges = [i for i in range(net.n_edges) if int(net.target[i]) == dest_node]
        g2 = gg.copy()
        for e in closed_edges:
            u, v = int(net.source[e]), int(net.target[e])
            if g2.has_edge(u, v) and g2[u][v]["idx"] == e:
                g2.remove_edge(u, v)
        t1, _ = route(g2, origin, dest_node)
        reach = "origin_equals_destination" if origin == dest_node else ("unreachable" if t1 is None else
                                                                          ("reachable_with_detour" if t0 is not None and t1 > t0 + 1e-6 else "reachable"))
        sid = "S18" if per in ("morning_peak", "evening_peak") and sc == "normal" else ("S17" if sc != "normal" else "S16")
        rows.append({"request_id": f"ER{i + 1:05d}", "vehicle_type": vc, "origin_node": origin, "destination_facility_id": dest_fac,
                     "destination_node": dest_node, "destination_selection": dest_sel, "request_timestamp": ts, "time_period": per,
                     "traffic_scenario": sc, "incident_context": json.dumps({"closed_edges": [rid[e] for e in closed_edges],
                                                                             "capacity_reduced_edges": [rid[e] for e in cap_edges],
                                                                             "capacity_multiplier": cap_mult,
                                                                             "rain": "heavy_rain profile" if sc == "heavy_rain" else None}),
                     "priority_mode": modes[i], "network_reachability": reach, "free_flow_time_normal_sec": None if t0 is None else round(t0, 1),
                     "free_flow_time_scenario_sec": None if t1 is None else round(t1, 1), "seed": 42_000_000 + i, "scenario_id": sid,
                     "data_classification": "synthetic", "personal_data": "none"})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------------------------------
INCIDENT_TYPES = {
    # type: count, capacity multiplier range, speed multiplier, duration range (min), closure, recovery profile, parameter source
    "minor_accident": (30, (0.5, 0.7), 0.8, (15, 45), False, "linear_15min", "config incidents.minor_accident (cap 0.6, median 25 min) +/- range"),
    "major_accident": (20, (0.2, 0.4), 0.6, (40, 120), False, "linear_30min", "config incidents.major_accident (cap 0.3, median 50 min) +/- range"),
    "complete_road_closure": (15, (0.0, 0.0), 0.0, (30, 240), True, "immediate_reopen", "config incidents.road_closure (median 60 min); range assumed"),
    "vehicle_breakdown": (20, (0.6, 0.8), 0.9, (10, 40), False, "immediate", "config incidents.vehicle_breakdown (cap 0.7, median 20 min)"),
    "road_construction": (10, (0.4, 0.6), 0.7, (240, 720), False, "staged_30min", "config incidents.road_works (cap 0.5, median 180 min); longer range assumed"),
    "heavy_rain": (10, (0.86, 0.86), 0.9, (60, 240), False, "linear_30min", "config weather.heavy_rain (HCM-type ~14 % capacity loss)"),
    "waterlogging": (15, (0.2, 0.5), 0.4, (120, 480), False, "linear_60min", "assumption; no drainage / elevation data: hypothetical locations"),
    "public_gathering": (10, (0.3, 0.6), 0.6, (90, 240), False, "linear_30min", "assumption; edges near commercial / hub zones"),
    "signal_failure": (20, (0.6, 0.8), 1.0, (30, 180), False, "immediate", "assumption: failed signal -> priority-type operation (config unsignalized_approach_factor 0.75)"),
}


def incident_library(net, att, zones, rng) -> pd.DataFrame:
    rid = np.asarray(net.road_id, str)
    hc = net.edges["highway_class"].astype(str).str.replace("_link", "", regex=False).to_numpy()
    nonconn = ~att["is_junction_connector"].to_numpy()
    w_class = pd.Series(hc).map({"trunk": 3.0, "primary": 3.0, "secondary": 2.0, "tertiary": 1.5}).fillna(1.0).to_numpy()
    ctrl_clusters = att.loc[att["phases"] > 0].groupby("cluster_id")["road_id"].apply(list)
    hub = zones.sort_values("hub_score", ascending=False).head(6)
    hub_nodes = {int(x) for s in hub["loading_nodes"] for x in s.split(";")}
    near_hub = np.array([int(s) in hub_nodes or int(t) in hub_nodes for s, t in zip(net.source, net.target)])
    rows, k = [], 0
    for typ, (cnt, cap, spd, dur, closure, recov, src) in INCIDENT_TYPES.items():
        for j in range(cnt):
            k += 1
            period = ["morning_peak", "evening_peak", "daytime_normal", "night"][j % 4]
            h0, h1 = PERIOD_HOURS[period]
            start = int(rng.integers(h0 * 60, h1 * 60))
            duration = int(rng.integers(dur[0], dur[1] + 1))
            mult = float(np.round(rng.uniform(*cap), 2)) if cap[1] > cap[0] else cap[0]
            edge, inter, compat, stype = None, None, True, "synthetic_template"
            if typ == "heavy_rain":
                edge = "ALL"
            elif typ == "signal_failure":
                cl = int(ctrl_clusters.index[j % len(ctrl_clusters)])
                inter, edge = cl, ";".join(ctrl_clusters[cl])
            else:
                min_len = 80 if typ == "road_construction" else 40
                ok = nonconn & (net.length_m >= min_len)
                if typ == "public_gathering":
                    ok = ok & near_hub if (ok & near_hub).any() else ok
                p = np.where(ok, w_class, 0.0)
                e = int(rng.choice(net.n_edges, p=p / p.sum()))
                edge = rid[e]
                inter = int(att.at[e, "cluster_id"]) if att.at[e, "cluster_id"] >= 0 else None
                compat = bool(ok[e])
                if typ == "waterlogging":
                    stype = "hypothetical_location"
            sev = "low" if mult >= 0.7 else "medium" if mult >= 0.4 else "high" if mult > 0 else "closure"
            rows.append({"incident_id": f"INC{k:03d}", "incident_type": typ, "affected_edge_id": edge, "affected_intersection": inter,
                         "start_time": f"{start // 60:02d}:{start % 60:02d}", "start_minute_of_day": start, "duration_minutes": duration,
                         "severity": sev, "capacity_multiplier": 0.0 if closure else mult, "speed_multiplier": spd, "closure_status": closure,
                         "traffic_period": period, "recovery_profile": recov, "scenario_seed": 42_100_000 + k, "source_type": stype,
                         "parameter_source": src, "geometry_compatible": compat,
                         "compatibility_rule": {"heavy_rain": "network-wide", "signal_failure": "controlled junction cluster only",
                                                "road_construction": "non-connector edge >= 80 m"}.get(typ, "non-connector edge >= 40 m")})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------------------------------
def peak_profiles(cfg: dict, zones: pd.DataFrame) -> dict:
    d = cfg["demand"]
    wk, we = np.array(d["weekday_hourly_profile"]), np.array(d["weekend_hourly_profile"])
    edu = zones.sort_values("education_score", ascending=False).head(4)["zone_id"].tolist()
    com = zones.sort_values("commercial_score", ascending=False).head(4)["zone_id"].tolist()

    def prof(pid, name, hourly, window, scale=1.0, bias=d["directional_peak_bias"], zones_=None, note=""):
        return {"profile_id": pid, "name": name, "hourly_multipliers": [round(float(x), 3) for x in hourly], "evaluation_window_h": window,
                "demand_scale_vs_base": scale, "directional_peak_bias": bias, "focus_zones": zones_, "note": note, "source_type": ASSUMED}
    base = "relative to the configured weekday profile (config demand.weekday_hourly_profile, an assumed shape)"
    stress = wk.copy()
    stress[7:11] *= 1.3
    stress[16:20] *= 1.3
    school = wk.copy()
    school[[7, 13]] *= 1.25
    event = wk.copy()
    event[18:22] *= 1.15
    return {"base_daily_trips_v2": d.get("base_daily_trips"), "note": base, "profiles": [
        prof("P01", "early_morning", wk, [5, 8], note="pre-peak build-up"),
        prof("P02", "morning_peak", wk, [8, 11], note="residential -> commercial bias 0.65"),
        prof("P03", "midday", wk, [11, 16], bias=0.5),
        prof("P04", "afternoon_transition", wk, [14, 17], bias=0.5),
        prof("P05", "evening_peak", wk, [16, 20], note="commercial -> residential bias 0.65"),
        prof("P06", "late_night", wk, [22, 24], bias=0.5),
        prof("P07", "weekend", we, [10, 20], scale=d["weekend_volume_factor"], bias=0.5, note="Friday / Saturday"),
        prof("P08", "special_event", event, [18, 22], zones_=com[:1], note="attraction x2.5 to one zone for 2-4 h (config special_event_multiplier)"),
        prof("P09", "school_related", school, [7, 8], zones_=edu, note="zones ranked by OSM education POI score; school timing assumed"),
        prof("P10", "extreme_peak_stress", stress, [8, 11], scale=1.3, note="beyond the calibrated level; expected to approach the gridlock regime"),
    ]}


def diversion_scenarios(net, alt: pd.DataFrame, bn: pd.DataFrame, incl: pd.DataFrame, rng, eligible: np.ndarray, n_roads: int = 10) -> pd.DataFrame:
    """Source roads: non-connector edges of at least 40 m (an incident on a junction connector has no effect), bottlenecks first."""
    props = [0, 10, 20, 30, 40, 50, 75, 100]
    bott = set(bn.loc[(bn["period"] == "train_only") & (bn["entity_type"] == "road") & bn["is_bottleneck_top10pct"], "road_id"])
    r0 = alt[alt["route_rank"] == 0]
    use = {}
    for r in r0.itertuples():
        for e in r.ordered_edge_ids.split(";"):
            use.setdefault(e, []).append(r.od_id)
    acc = incl[incl["incident_type"].isin(["major_accident", "complete_road_closure", "minor_accident"])]
    cands = []
    ok_road = set(np.asarray(net.road_id, str)[eligible])
    for road, ods in use.items():
        if road not in ok_road:
            continue
        good = []
        for od in ods:
            a = alt[(alt["od_id"] == od) & (alt["route_rank"] > 0) & alt["reachable"]]
            a = a[~a["ordered_edge_ids"].str.split(";").map(lambda s: road in s)]
            if len(a):
                good.append((od, a.iloc[0]))
        if len(good) >= 3:
            cands.append((road, good))
    cands.sort(key=lambda x: (x[0] not in bott, -len(x[1]), x[0]))
    rid_list = list(np.asarray(net.road_id, str))
    rows, k = [], 0
    for road, good in cands[:n_roads]:
        base_routes = r0.set_index("od_id").loc[[od for od, _ in good], "ordered_edge_ids"]
        alt_first = {}
        for od, a in good:
            b = base_routes[od].split(";")
            ae = a["ordered_edge_ids"].split(";")
            alt_first[od] = next((e for e in ae if e not in b), ae[0])
        alt_road = pd.Series(alt_first).mode().iloc[0]
        inc = acc.iloc[int(rng.integers(len(acc)))]
        shared = sorted({e for od, a in good for e in set(a["ordered_edge_ids"].split(";")) & set(base_routes[od].split(";")) if e in bott})
        for p in props:
            k += 1
            rows.append({"diversion_id": f"DIV{k:03d}", "source_road": road, "source_sim_edge_index": rid_list.index(road),
                         "alternative_road": alt_road, "affected_od_pairs": ";".join(od for od, _ in good), "n_affected_od_pairs": len(good),
                         "alternative_route_ids": ";".join(a["route_id"] for _, a in good), "diversion_proportion_pct": p,
                         "start_time": "08:00", "duration_minutes": 120, "incident_context": inc["incident_type"],
                         "incident_capacity_multiplier": float(0.3 if inc["incident_type"] != "complete_road_closure" else 0.0),
                         "demand_level": "calibrated base (V2.1 demand)", "valid_candidate_paths": True,
                         "connectivity_verified": "every diverted OD keeps a contiguous alternative route avoiding the source road",
                         "shared_bottlenecks": ";".join(shared) if shared else None, "random_seed": 42, "scenario_id": "S11"})
    return pd.DataFrame(rows)


def adoption_profiles(seed: int) -> dict:
    return {"levels_pct": [0, 25, 50, 75, 100], "assignment": {
        "unit": "trip cohort = (od_index, departure_interval, cohort_k) with K = 20 equal cohorts of the realised OD demand",
        "rule": "cohort adopts at level L if u < L/100, u = SHA-256(seed:od_index:interval:cohort_k) / 2^256",
        "property": "nested: every adopter at 25 % also adopts at 50 %, 75 % and 100 %; demand (Poisson draw) identical across levels",
        "seed": seed, "anonymous": True},
        "sample_u": {f"{od}:{t}:{c}": round(int(hashlib.sha256(f"{seed}:{od}:{t}:{c}".encode()).hexdigest(), 16) / 2 ** 256, 6)
                     for od in range(2) for t in (96, 97) for c in range(3)},
        "comparison_protocol": "same seed, demand, incidents and initial state; only the adopters' route choice follows the strategy"}


def signal_plans(cfg: dict) -> dict:
    j = cfg["junctions"]
    base = {"cycle_s": j["cycle_s"], "green_split": j["green_split"], "lost_time_per_phase_s": j["lost_time_per_phase_s"]}

    def plan(pid, name, kind, desc, **kw):
        return {"plan_id": pid, "name": name, "type": kind, "description": desc, **kw, "simulation_only": True, "source_type": ASSUMED}
    return {"note": "Simulation-only signal configurations. No interface with real traffic infrastructure.", "plans": [
        plan("SP01", "fixed_time_baseline_240", "fixed_time", "V2 baseline: 240 s, equal split, one approach per phase", **base),
        plan("SP02", "fixed_180", "fixed_time", "shorter cycle", cycle_s=180, green_split="equal"),
        plan("SP03", "fixed_120", "fixed_time", "short cycle", cycle_s=120, green_split="equal"),
        plan("SP04", "fixed_90", "fixed_time", "very short cycle (tested only off-peak)", cycle_s=90, green_split="equal"),
        plan("SP05", "saturation_proportional_240", "fixed_time", "green proportional to approach saturation flow", cycle_s=240, green_split="saturation_proportional"),
        plan("SP06", "tod_night_120", "time_of_day", "120 s 22-06, 240 s otherwise",
             time_of_day_plans=[{"from_hour": 0, "to_hour": 6, "cycle_s": 120}, {"from_hour": 22, "to_hour": 24, "cycle_s": 120}]),
        plan("SP07", "tod_night_90_shoulder_150", "time_of_day", "90 s night, 150 s shoulders, 240 s day",
             time_of_day_plans=[{"from_hour": 0, "to_hour": 6, "cycle_s": 90}, {"from_hour": 6, "to_hour": 7, "cycle_s": 150},
                                {"from_hour": 21, "to_hour": 22, "cycle_s": 150}, {"from_hour": 22, "to_hour": 24, "cycle_s": 90}]),
        plan("SP08", "tod_night_60", "time_of_day", "60 s night (stress test of short cycles)",
             time_of_day_plans=[{"from_hour": 0, "to_hour": 6, "cycle_s": 60}, {"from_hour": 6, "to_hour": 7, "cycle_s": 120},
                                {"from_hour": 21, "to_hour": 22, "cycle_s": 120}, {"from_hour": 22, "to_hour": 24, "cycle_s": 60}]),
        plan("SP09", "tod_midday_180", "time_of_day", "SP07 + 180 s 11-16",
             time_of_day_plans=[{"from_hour": 0, "to_hour": 6, "cycle_s": 90}, {"from_hour": 6, "to_hour": 7, "cycle_s": 150},
                                {"from_hour": 11, "to_hour": 16, "cycle_s": 180}, {"from_hour": 21, "to_hour": 22, "cycle_s": 150},
                                {"from_hour": 22, "to_hour": 24, "cycle_s": 90}]),
        plan("SP10", "peak_long_cycle_285", "time_of_day", "285 s in peaks (upper DHUTS-observed range), 240 s otherwise",
             time_of_day_plans=[{"from_hour": 8, "to_hour": 11, "cycle_s": 285}, {"from_hour": 16, "to_hour": 20, "cycle_s": 285}]),
        plan("SP11", "demand_responsive_simplified", "demand_responsive_hourly",
             "cycle chosen per hour from the previous day's hourly network inflow tercile: low 120 s, mid 180 s, high 240 s (no real-time detection)",
             tercile_cycles_s=[120, 180, 240]),
        plan("SP12", "incident_signal_failure", "degradation", "failed junction: approaches revert to priority-type operation (capacity x0.75 of saturation, no cycle)",
             unsignalized_approach_factor=cfg["capacity_v2"]["unsignalized_approach_factor"]),
        plan("SP13", "incident_extended_red", "degradation", "one approach gets green x0.5 for the incident duration (blocked exit)", green_multiplier=0.5),
        plan("SP14", "emergency_preemption_hypothetical", "emergency_priority_experimental",
             "approach on the emergency route receives green for up to 60 s when the probe is within 1 interval; conflicting approaches red; "
             "2-cycle recovery to the base plan", max_priority_green_s=60, recovery_cycles=2, min_conflicting_green_s=10),
        plan("SP15", "emergency_green_wave_hypothetical", "emergency_priority_experimental",
             "consecutive approaches on the emergency corridor offset to the probe travel time; at most one request at a time per junction cluster",
             max_concurrent_requests_per_cluster=1, recovery_cycles=2),
    ]}


def sensor_failures() -> dict:
    p = []
    for i, r in enumerate([5, 10, 20, 30], 1):
        p.append({"profile_id": f"SF{i:02d}", "type": "random_missing", "missing_rate": r / 100, "scope": "all roads", "duration": "whole evaluation window"})
    k = len(p)
    for scope in ("single_road", "neighborhood_2_hops", "corridor_route"):
        for m in (15, 30, 60):
            k += 1
            p.append({"profile_id": f"SF{k:02d}", "type": "outage", "scope": scope, "duration_minutes": m, "recovery": "immediate at end"})
    for lag in (1, 2, 3):
        k += 1
        p.append({"profile_id": f"SF{k:02d}", "type": "delayed_readings", "delay_intervals": lag, "scope": "all roads"})
    for cv in (0.05, 0.10, 0.20):
        k += 1
        p.append({"profile_id": f"SF{k:02d}", "type": "noisy_observations", "speed_noise_cv": cv, "flow_noise_cv": cv * 1.5, "scope": "all roads"})
    k += 1
    p.append({"profile_id": f"SF{k:02d}", "type": "stuck_value", "scope": "single_road", "duration_minutes": 60, "rule": "last value repeated"})
    k += 1
    p.append({"profile_id": f"SF{k:02d}", "type": "gradual_recovery", "scope": "neighborhood_2_hops", "duration_minutes": 60,
              "rule": "missing 100 % -> 0 % linearly over the last 30 min"})
    k += 1
    p.append({"profile_id": f"SF{k:02d}", "type": "combined", "components": ["SF02", "SF10", "SF20"], "scope": "mixed"})
    k += 1
    p.append({"profile_id": f"SF{k:02d}", "type": "peak_hour_outage", "scope": "corridor_route", "duration_minutes": 60, "window": "08:00-09:00"})
    for x in p:
        x.update({"ground_truth": "kept unchanged in true_* columns; only observable columns are degraded", "source_type": ASSUMED})
    return {"note": "Applied to observable columns only; evaluation always uses the untouched ground truth.", "profiles": p}


def weather_profiles(w: pd.DataFrame, cfg: dict) -> dict:
    out = {"note": "Distributions informed by Open-Meteo hourly reanalysis-based data for Dhaka (not rain gauges). "
                   "Synthetic traffic dates are not causally linked to this weather.", "observed_distribution": {}, "profiles": []}
    if len(w):
        for name, g in w.groupby("source_file"):
            pr = g["precipitation_mm"].astype(float)
            wet = pr[pr >= 0.5]
            out["observed_distribution"][name] = {"hours": int(len(g)), "total_mm": round(float(pr.sum()), 1),
                                                  "wet_hour_share_ge_0_5mm": round(float((pr >= 0.5).mean()), 4),
                                                  "heavy_hour_share_ge_4mm": round(float((pr >= 4).mean()), 4),
                                                  "wet_hour_intensity_quantiles_mm_h": {q: round(float(wet.quantile(q)), 2) for q in (0.5, 0.75, 0.9, 0.99)} if len(wet) else {},
                                                  "max_mm_h": round(float(pr.max()), 1),
                                                  "wet_days_share": round(float(g.assign(d=g["timestamp"].dt.date).groupby("d")["precipitation_mm"].sum().ge(1).mean()), 4)}
    lr, hr = cfg["weather"]["light_rain"], cfg["weather"]["heavy_rain"]
    out["profiles"] = [
        {"profile_id": "W01", "name": "dry", "intensity_mm_h": 0, "capacity_multiplier": 1.0, "speed_multiplier": 1.0},
        {"profile_id": "W02", "name": "light_rain", "intensity_mm_h": lr["intensity_mm_h"], "capacity_multiplier": lr["capacity_multiplier"], "speed_multiplier": lr["speed_multiplier"], "duration_h": [1, 3]},
        {"profile_id": "W03", "name": "heavy_rain", "intensity_mm_h": hr["intensity_mm_h"], "capacity_multiplier": hr["capacity_multiplier"], "speed_multiplier": hr["speed_multiplier"], "duration_h": [1, 4]},
        {"profile_id": "W04", "name": "heavy_rain_peak", "intensity_mm_h": [8, 30], "capacity_multiplier": hr["capacity_multiplier"], "speed_multiplier": hr["speed_multiplier"], "window": "08:00-10:00"},
        {"profile_id": "W05", "name": "local_flooding", "intensity_mm_h": [15, 40], "capacity_multiplier": 0.86, "speed_multiplier": 0.9,
         "waterlogged_edges": "incident_library waterlogging templates (hypothetical locations)", "edge_capacity_multiplier": [0.2, 0.5], "duration_h": [2, 8]},
    ]
    for p in out["profiles"]:
        p["source_type"] = "config weather.* (HCM-type assumption)" if p["profile_id"] in ("W01", "W02", "W03") else ASSUMED
        p["hypothetical"] = True
    return out


def special_events(zones: pd.DataFrame) -> dict:
    def top(col, n=1):
        return zones.sort_values(col, ascending=False).head(n)["zone_id"].tolist()
    ev = [
        {"event_id": "EV01", "type": "sudden_travel_demand", "zones": top("production_weight"), "direction": "origin", "multiplier": 2.0, "duration_h": [1, 2]},
        {"event_id": "EV02", "type": "transport_hub_crowding", "zones": top("hub_score"), "direction": "both", "multiplier": 1.8, "duration_h": [2, 3]},
        {"event_id": "EV03", "type": "school_dismissal", "zones": top("education_score", 3), "direction": "origin", "multiplier": 1.5, "window": "13:00-14:00"},
        {"event_id": "EV04", "type": "office_dismissal", "zones": top("commercial_score", 3), "direction": "origin", "multiplier": 1.4, "window": "17:00-18:30"},
        {"event_id": "EV05", "type": "commercial_area_demand", "zones": top("commercial_score", 2), "direction": "destination", "multiplier": 1.6, "window": "18:00-21:00"},
        {"event_id": "EV06", "type": "special_event_attraction", "zones": top("attraction_weight"), "direction": "destination", "multiplier": 2.5, "duration_h": [2, 4]},
        {"event_id": "EV07", "type": "multiple_concurrent_disruptions", "components": ["EV04", "W03", "INC031", "INC046"], "window": "17:00-19:00"},
    ]
    for e in ev:
        e.update({"hypothetical": True, "source_type": ASSUMED, "not_a_historical_incident": True})
    return {"note": "Hypothetical events on real zone IDs (zones from OSM POI scores). Not historical events.", "events": ev}


def network_impact_pairs(div: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (src, inc), g in div.groupby(["source_road", "incident_context"], sort=False):
        for r in g[g["diversion_proportion_pct"] > 0].itertuples():
            rows.append({"pair_id": f"NIP{len(rows) + 1:03d}", "scenario_id": "S11", "diversion_id": r.diversion_id, "source_road": src,
                         "incident_context": inc, "incident_capacity_multiplier": r.incident_capacity_multiplier,
                         "reference_configuration": json.dumps({"incident": inc, "edge": src, "diversion_pct": 0}),
                         "intervention_configuration": json.dumps({"incident": inc, "edge": src, "diversion_pct": int(r.diversion_proportion_pct),
                                                                   "alternative_route_ids": r.alternative_route_ids}),
                         "identical_demand": True, "identical_initial_conditions": True, "identical_seed": 42, "identical_incident_schedule": True,
                         "warmup_window": "00:00-08:00", "measurement_window": "08:00-10:00", "recovery_window": "10:00-13:00",
                         "pilot_executed": False, "pilot_result_file": None})
    return pd.DataFrame(rows)


def emergency_priority_pairs(req: pd.DataFrame, n: int = 80) -> pd.DataFrame:
    amb = req[(req["vehicle_type"] == "ambulance")]
    pick = amb.sort_values(["traffic_scenario", "time_period", "request_id"]).groupby(["traffic_scenario", "time_period"]).head(3).head(n)
    rows = []
    for r in pick.itertuples():
        for mode in ("emergency_aware_routing", "signal_priority_corridor_hypothetical"):
            rows.append({"pair_id": f"EPP{len(rows) + 1:03d}", "emergency_request_id": r.request_id, "scenario_id": r.scenario_id,
                         "origin_node": r.origin_node, "destination_node": r.destination_node, "hospital_id": r.destination_facility_id,
                         "request_timestamp": r.request_timestamp, "traffic_scenario": r.traffic_scenario, "reference_mode": "normal_routing",
                         "comparison_mode": mode, "identical_traffic_state": True, "network_reachability": r.network_reachability,
                         "evaluation_type": "passive_probe_feasible" if mode == "emergency_aware_routing" else "requires_active_simulation (future)"})
    return pd.DataFrame(rows).head(100)


RESULT_SCHEMAS = {
    "network_impact_results": ["scenario_id", "strategy_id", "road_id", "timestamp", "baseline_speed", "intervention_speed", "delta_speed",
                               "baseline_travel_time", "intervention_travel_time", "delta_travel_time", "baseline_queue", "intervention_queue",
                               "delta_queue", "impact_type", "hop_distance", "recovery_time"],
    "emergency_priority_results": ["emergency_request_id", "scenario_id", "origin_node", "destination_node", "hospital_id", "normal_eta", "priority_eta",
                                   "response_time_saved", "additional_network_delay", "affected_intersections", "additional_queue", "recovery_time",
                                   "route_distance", "unserved_status"],
    "congestion_alert_results": ["alert_id", "road_id", "prediction_timestamp", "prediction_horizon", "predicted_level", "actual_level", "event_start",
                                 "warning_lead_time", "false_alarm", "missed_event", "prediction_confidence"],
}


def scenario_catalog(incl: pd.DataFrame, div: pd.DataFrame, req: pd.DataFrame, net) -> dict:
    def inc(t, i=0):
        r = incl[incl["incident_type"] == t].iloc[i]
        return {"incident_id": r["incident_id"], "affected_edge_id": r["affected_edge_id"], "affected_intersection": None if pd.isna(r["affected_intersection"]) else int(r["affected_intersection"]),
                "start_time": r["start_time"], "duration_minutes": int(r["duration_minutes"]), "capacity_multiplier": float(r["capacity_multiplier"])}
    d0 = div.iloc[0]
    # S19: two morning-peak incidents (library index 4 = morning period) on different roads, applied at a common start time
    pair = [inc("major_accident", 4), inc("minor_accident", 4)]
    s19 = {"incidents": [x["incident_id"] for x in pair], "common_start_time": min(x["start_time"] for x in pair),
           "note": "both incidents start at common_start_time with their own duration and capacity multiplier"}
    std = {"warm_up": "00:00 to the start (same day)", "metrics": ["network speed", "TSTT incl. origin waiting", "queue", "unfinished trips"]}
    S = [
        ("S01", "Normal traffic", "reference weekday behaviour", "P03", None, "executable", "historical V2.1 days"),
        ("S02", "Morning rush hour", "peak congestion and prediction", "P02", None, "executable", "weekday 08-11"),
        ("S03", "Evening rush hour", "peak congestion and prediction", "P05", None, "executable", "weekday 16-20"),
        ("S04", "Weekend traffic", "lower demand day type", "P07", None, "executable", "Friday / Saturday"),
        ("S05", "Minor accident", "local capacity loss", "P02", inc("minor_accident"), "executable", None),
        ("S06", "Major accident", "spillback and diversion need", "P02", inc("major_accident"), "executable", None),
        ("S07", "Complete road closure", "rerouting and unserved demand", "P02", inc("complete_road_closure"), "executable", None),
        ("S08", "Heavy rain", "network-wide capacity and speed loss", "P05", inc("heavy_rain"), "executable", None),
        ("S09", "Waterlogging", "severe local capacity loss (hypothetical location)", "P05", inc("waterlogging"), "executable", None),
        ("S10", "Demand surge", "demand above calibrated level", "P10", None, "executable", None),
        ("S11", "Traffic diversion", "network-wide impact of diversion", "P02", {"diversion_id": d0["diversion_id"], "source_road": d0["source_road"]}, "pilot_executed", None),
        ("S12", "Sensor failure", "prediction robustness to missing data", "P02", {"sensor_profile": "SF03"}, "executable", None),
        ("S13", "Delayed observations", "stale inputs", "P02", {"sensor_profile": "SF14"}, "executable", None),
        ("S14", "Prediction error", "routing robustness to forecast error", "P02", {"forecast_error": "persistence baseline errors"}, "future_phase", None),
        ("S15", "Partial recommendation adoption", "compliance sensitivity", "P02", {"adoption_levels": [0, 25, 50, 75, 100]}, "future_phase", None),
        ("S16", "Emergency vehicle", "emergency routing in normal traffic", "P03", {"requests": int((req["scenario_id"] == "S16").sum())}, "passive_probe_pilot", None),
        ("S17", "Emergency vehicle with accident", "routing around incidents", "P02", {"requests": int((req["scenario_id"] == "S17").sum())}, "passive_probe_pilot", None),
        ("S18", "Emergency vehicle during rush hour", "peak emergency routing", "P05", {"requests": int((req["scenario_id"] == "S18").sum())}, "passive_probe_pilot", None),
        ("S19", "Multiple simultaneous incidents", "interacting disruptions", "P05", s19, "executable", None),
        ("S20", "Post-incident recovery", "recovery dynamics", "P02", inc("major_accident", 2), "executable", None),
    ]
    E = "emergency"
    # per-scenario evaluation window (start, minutes), expected qualitative behaviour (a hypothesis to check, not a result),
    # reference strategy and extra datasets / metrics
    SPEC = {
        "S01": ("08:00", 120, "free flow on most edges; delay concentrated at signal-controlled approaches", None, [], []),
        "S02": ("08:00", 180, "queues grow at controlled approaches and bottlenecks from 08:00, peak about 09:00-10:00", None, ["datasets/scenarios/peak_hour_profiles.json"], []),
        "S03": ("17:00", 180, "evening queues similar to the morning; slower recovery after 20:00", None, ["datasets/scenarios/peak_hour_profiles.json"], []),
        "S04": ("10:00", 240, "lower demand (weekend factor 0.75); shorter queues", None, ["datasets/scenarios/peak_hour_profiles.json"], []),
        "S05": (None, None, "local speed drop on the affected edge, short spillback, quick recovery", None, [], ["recovery time"]),
        "S06": (None, None, "spillback to upstream edges; diversion benefit expected on alternatives", None, [], ["recovery time", "secondary congestion"]),
        "S07": (None, None, "reroute; unserved trips for OD pairs whose every candidate path uses the closed edge", None, ["datasets/derived/od_connectivity.parquet", "datasets/derived/road_criticality.parquet"], ["unserved trips", "recovery time"]),
        "S08": (None, None, "network-wide capacity loss (about 14 %); speeds fall everywhere, most on near-saturated edges", None, ["datasets/scenarios/weather_profiles.json"], []),
        "S09": (None, None, "severe local capacity loss for hours (hypothetical location); long spillback", None, ["datasets/scenarios/weather_profiles.json"], ["recovery time"]),
        "S10": ("08:00", 180, "near-saturation: network speed falls sharply above 0.55 x V1 demand (calibration report)", None, ["datasets/scenarios/peak_hour_profiles.json", "datasets/scenarios/special_events.json"], ["unfinished trips", "standstill edges"]),
        "S11": ("08:00", 120, "relief on the source road, extra delay on the alternative and its dependent roads", None, ["datasets/scenarios/diversion_scenarios.parquet", "datasets/scenarios/network_impact_pairs.parquet", "datasets/derived/road_dependencies.parquet"], ["delta TSTT", "secondary congestion", "recovery time"]),
        "S12": ("08:00", 120, "traffic unchanged; prediction inputs missing on the failed sensors", None, ["datasets/scenarios/sensor_failure_profiles.json"], ["prediction MAE on affected roads"]),
        "S13": ("08:00", 120, "traffic unchanged; prediction inputs stale", None, ["datasets/scenarios/sensor_failure_profiles.json"], ["prediction MAE", "route quality"]),
        "S14": ("08:00", 120, "route quality degrades as forecast error grows; break-even error level to be measured", None, ["datasets/validation/v2_1/baseline_metrics.json"], ["TSTT", "prediction MAE"]),
        "S15": ("08:00", 120, "benefit of coordination changes non-linearly with adoption", None, ["datasets/scenarios/adoption_profiles.json"], ["TSTT", "P95 detour"]),
        "S16": ("08:00", 120, "emergency travel time close to the congestion-aware route time", E, ["datasets/supplementary/emergency_requests.parquet", "datasets/derived/hospital_access_mapping.parquet"], ["response time"]),
        "S17": ("08:00", 120, "detour around the incident; some requests unreachable when the hospital access is closed", E, ["datasets/supplementary/emergency_requests.parquet", "datasets/scenarios/incident_library.parquet"], ["response time", "unserved requests"]),
        "S18": ("17:00", 180, "longest emergency delays at controlled approaches; signal priority bound largest here", E, ["datasets/supplementary/emergency_requests.parquet", "datasets/derived/signal_approaches.parquet"], ["response time", "additional general traffic delay"]),
        "S19": (None, None, "two disruptions interact when their spillback areas overlap", None, ["datasets/derived/road_dependencies.parquet"], ["recovery time", "secondary congestion"]),
        "S20": (None, None, "queues dissipate after clearance; recovery time measured until speed returns to the matched normal day", None, [], ["recovery time", "residual queue"]),
    }
    rid = set(np.asarray(net.road_id, str))
    inc_by_id = incl.set_index("incident_id")
    cat = []
    for sid, name, purpose, profile, conf, status, extra in S:
        roads = []
        if isinstance(conf, dict):
            for key in ("affected_edge_id", "source_road"):
                if conf.get(key) and conf[key] != "ALL":
                    roads += str(conf[key]).split(";")
            for iid in conf.get("incidents", []):
                roads += str(inc_by_id.at[iid, "affected_edge_id"]).split(";")
        start, dur, behaviour, ref, extra_ds, extra_m = SPEC[sid]
        if start is None:
            start = (conf or {}).get("start_time", "08:00") if isinstance(conf, dict) and "start_time" in conf else "08:00"
            dur = (conf or {}).get("duration_minutes", 120) if isinstance(conf, dict) and "duration_minutes" in conf else 120
            if conf and "incidents" in conf:
                start, dur = conf["common_start_time"], int(inc_by_id.loc[conf["incidents"], "duration_minutes"].max())
        cat.append({"scenario_id": sid, "name": name, "description": f"{name} ({extra})" if extra else name, "research_purpose": purpose,
                    "initial_traffic_state": "simulation from empty network at 00:00 with warm-up", "demand_profile": profile, "random_seed": 42,
                    "incident_configuration": conf, "affected_roads": roads, "affected_roads_resolve": all(r in rid for r in roads),
                    "affected_intersections": [conf["affected_intersection"]] if isinstance(conf, dict) and conf.get("affected_intersection") is not None else [],
                    "start_time": start, "duration_minutes": int(dur),
                    "warm_up_duration": std["warm_up"], "evaluation_duration_minutes": int(max(dur, 120)), "recovery_duration_minutes": 180,
                    "reference_strategy": ("E1 (normal routing for the emergency vehicle); general traffic as in the reference day" if ref == E
                                           else "A (shortest distance) or B (current fastest travel time); current fixed-time signals"),
                    "future_intervention_strategy": {"S11": "D-F (coordinated diversion)", "S14": "C / E (predicted fastest, predictive coordinated) under forecast error",
                                                     "S15": "D-F at adoption 0/25/50/75/100 %", "S16": "E1 vs E2", "S17": "E1 vs E2",
                                                     "S18": "E1 vs E2 vs E3 (E3 requires active simulation)"}.get(sid, "C-F (Phase 2+)"),
                    "required_datasets": ["datasets/synthetic/v2_1", "datasets/scenarios/incident_library.parquet", "datasets/derived/alternative_paths.parquet", *extra_ds],
                    "expected_qualitative_behavior": behaviour + " (hypothesis, not a measured result)",
                    "evaluation_metrics": std["metrics"] + extra_m, "acceptance_criteria": "vehicle conservation residual < 1e-6; reproducible with the seed",
                    "known_limitations": "aggregate fluid model; assumed signal timing; synthetic demand",
                    "implementation_status": status})
    return {"scenarios": cat}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"])
    a = p.parse_args()
    version = a.version if (dataset_dirs(a.version)["synthetic"] / "historical_traffic.parquet").exists() else "v2"
    cfg = load_config(version=version)
    SCN.mkdir(parents=True, exist_ok=True)
    net = load_sim_network(cfg)
    att = junction_attributes(net, cfg)
    zones = pd.read_parquet(dataset_dirs(version)["synthetic"] / "demand_zones.parquet")
    hosp, emerg = pd.read_parquet(SUP / "hospitals.parquet"), pd.read_parquet(SUP / "emergency_facilities.parquet")
    write_json(SUP / "emergency_vehicle_profiles.json", vehicle_profiles())
    req = emergency_requests(net, att, zones, hosp, emerg, np.random.default_rng(a.seed + 1))
    req.to_parquet(SUP / "emergency_requests.parquet", index=False)
    LOG.info("emergency requests %d: %s", len(req), req["network_reachability"].value_counts().to_dict())
    incl = incident_library(net, att, zones, np.random.default_rng(a.seed + 2))
    incl.to_parquet(SCN / "incident_library.parquet", index=False)
    write_json(SCN / "peak_hour_profiles.json", peak_profiles(cfg, zones))
    alt, bn = pd.read_parquet(DER / "alternative_paths.parquet"), pd.read_parquet(DER / "bottlenecks.parquet")
    eligible = (~att["is_junction_connector"].to_numpy()) & (net.length_m >= 40)
    div = diversion_scenarios(net, alt, bn, incl, np.random.default_rng(a.seed + 3), eligible)
    div.to_parquet(SCN / "diversion_scenarios.parquet", index=False)
    write_json(SCN / "adoption_profiles.json", adoption_profiles(a.seed))
    write_json(SCN / "signal_plans.json", signal_plans(cfg))
    write_json(SCN / "sensor_failure_profiles.json", sensor_failures())
    w = pd.read_parquet(SUP / "weather_dhaka_hourly.parquet") if (SUP / "weather_dhaka_hourly.parquet").exists() else pd.DataFrame()
    write_json(SCN / "weather_profiles.json", weather_profiles(w, cfg))
    write_json(SCN / "special_events.json", special_events(zones))
    nip = network_impact_pairs(div)
    pilot = SCN / "pilots" / "network_impact_pilot_summary.json"
    if pilot.exists():
        done = {x["pair_id"] for x in read_json(pilot).get("pairs", [])}
        nip["pilot_executed"] = nip["pair_id"].isin(done)
        nip.loc[nip["pilot_executed"], "pilot_result_file"] = "datasets/scenarios/pilots/network_impact_pilot_results.parquet"
    nip.to_parquet(SCN / "network_impact_pairs.parquet", index=False)
    epp = emergency_priority_pairs(req)
    epp.to_parquet(SCN / "emergency_priority_pairs.parquet", index=False)
    write_json(SCN / "result_schemas.json", {"note": "Columns of future result tables. No values are stored until real runs exist.", **RESULT_SCHEMAS})
    write_json(SCN / "scenario_catalog.json", scenario_catalog(incl, div, req, net))
    LOG.info("incidents %d, diversions %d (roads %d), impact pairs %d, priority pairs %d", len(incl), len(div), div["source_road"].nunique(), len(nip), len(epp))


if __name__ == "__main__":
    main()
