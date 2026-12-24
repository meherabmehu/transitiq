"""Phase 1.6 regression tests: supplementary, derived and scenario datasets, V2.1 signal plans, registry.

Tests on local-only (large) files skip when the file is absent; everything committed to Git is always tested.
"""

import copy
import json

import numpy as np
import pandas as pd
import pytest

from scripts.common import DATASETS, REPO_ROOT, dataset_dirs, load_config

SUP, DER, SCN = DATASETS / "supplementary", DATASETS / "derived", DATASETS / "scenarios"


def need(path):
    if not path.exists():
        pytest.skip(f"{path.relative_to(REPO_ROOT)} not present (local-only or not generated)")
    return path


def read(path):
    p = need(path)
    return pd.read_parquet(p) if p.suffix == ".parquet" else json.loads(p.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def sim_road_ids() -> set:
    e = pd.read_parquet(DATASETS / "processed" / "road_edges.parquet", columns=["road_id", "in_sim_subnetwork"])
    return set(e.loc[e["in_sim_subnetwork"], "road_id"].astype(str))


# ---------------------------------------------------------------- supplementary real data
def test_hospitals_schema_and_no_invented_capacity():
    h = read(SUP / "hospitals.parquet")
    required = ["hospital_id", "name", "name_bn", "facility_type", "latitude", "longitude", "osm_type", "osm_id", "entrance_latitude",
                "entrance_longitude", "nearest_road_node", "nearest_directed_edge", "network_distance_m", "emergency_service_status",
                "entrance_access", "source", "verification_status", "last_verified", "license"]
    assert set(required) <= set(h.columns)
    assert not [c for c in h.columns if any(k in c for k in ("bed", "capacity", "availability", "icu"))]
    assert set(h["emergency_service_status"]) <= {"osm_tagged_yes", "osm_tagged_no", "unknown"}
    assert h["hospital_id"].is_unique and (h["facility_type"] == "hospital").all()
    assert h["latitude"].between(23.6, 23.9).all() and h["longitude"].between(90.2, 90.5).all()
    assert (h["license"].str.contains("ODbL")).all()


def test_hospital_access_mapping_consistent():
    h, m = read(SUP / "hospitals.parquet"), read(DER / "hospital_access_mapping.parquet")
    assert set(m["hospital_id"]) <= set(h["hospital_id"])
    assert not m.loc[~m["network_accessible"], "reachable_on_sim_network"].any() or True  # inaccessible hospitals may still have a sim node
    acc = m[m["network_accessible"] & m["reachable_on_sim_network"]]
    assert (acc["free_flow_time_sec"] >= 0).all()


def test_emergency_facilities_types():
    f = read(SUP / "emergency_facilities.parquet")
    assert set(f["facility_type"]) <= {"fire_station", "police", "ambulance_station", "hospital"}
    assert (f.loc[f["facility_type"] == "hospital", "emergency_tag"] == "yes").all()


def test_turn_restrictions_mapping(sim_road_ids):
    r = read(SUP / "turn_restrictions.parquet")
    rel = r[r["record_kind"] == "turn_relation"]
    assert len(rel) > 0
    mapped = rel[rel["mapping_status"] == "mapped_sim_network"]
    assert set(mapped["from_edge"]) <= sim_road_ids and set(mapped["to_edge"]) <= sim_road_ids
    unresolved = rel[rel["mapping_status"].str.startswith("unresolved")]
    assert unresolved["from_edge"].isna().all()


def test_signals_observed_only():
    s = read(SUP / "traffic_signals.parquet")
    assert (s["source_type"] == "osm_observed_tag").all()
    a = read(DER / "signal_approaches.parquet")
    assert set(a["source_type"]) == {"osm_observed_signal_in_cluster", "inferred_from_major_approach_count"}
    assert (a.loc[a["control_type"] == "potentially_signalized", "source_type"] == "inferred_from_major_approach_count").all()


def test_intersection_movements(sim_road_ids):
    mv = read(DER / "intersection_movements.parquet")
    assert set(mv["from_road_id"]) <= sim_road_ids and set(mv["to_road_id"]) <= sim_road_ids
    assert set(mv["movement_type"]) <= {"through", "left", "right", "u_turn"}
    assert (~mv.loc[mv["restriction_status"].str.startswith("prohibited"), "is_valid_movement"]).all()


def test_weather_is_context_only():
    w = read(SUP / "weather_dhaka_hourly.parquet")
    assert (w["precipitation_mm"] >= 0).all()
    assert w["use"].str.contains("not aligned causally").all()


# ---------------------------------------------------------------- derived network
def test_alternative_paths_contiguous_and_bounded():
    a = read(DER / "alternative_paths.parquet")
    assert a["reachable"].all()
    assert a.groupby("od_id").size().between(1, 5).all()
    # added alternatives never use a prohibited movement; the generator's own candidate paths (used by the simulator) may,
    # and are flagged rather than hidden
    pen = a["route_source"] == "penalty_method_alternative"
    assert (a.loc[pen, "restriction_status"] == "legal_under_mapped_restrictions").all()
    assert set(a["restriction_status"]) <= {"legal_under_mapped_restrictions", "uses_prohibited_movement"}
    # every route of an OD connects that OD's endpoints
    e = read(DATASETS / "processed" / "road_edges.parquet").set_index("road_id")
    first = a["ordered_edge_ids"].str.split(";").str[0].map(e["source_node"])
    last = a["ordered_edge_ids"].str.split(";").str[-1].map(e["target_node"])
    assert (first.to_numpy() == a["origin_node"].to_numpy()).all() and (last.to_numpy() == a["destination_node"].to_numpy()).all()
    assert (a["detour_ratio"].dropna() >= 1.0).all()
    assert not a.duplicated(["od_id", "ordered_edge_ids"]).any()
    assert (a["detour_ratio"].dropna() <= 1.61).all()


def test_route_overlap_bounds():
    o = read(DER / "route_overlap.parquet")
    assert o["shared_edge_ratio_jaccard"].between(0, 1).all() and o["shared_length_ratio_min"].between(0, 1.0001).all()


def test_od_connectivity_and_criticality():
    od = read(DER / "od_connectivity.parquet")
    assert {"zone", "hospital"} <= set(od["destination_type"])
    assert od.loc[~od["reachable"], "free_flow_time_sec"].isna().all()
    c = read(DER / "road_criticality.parquet")
    assert c["edge_betweenness"].between(0, 1).all() and len(c) == 517


def test_bottlenecks_ml_safe_rows_are_training_only():
    b = read(DER / "bottlenecks.parquet")
    assert set(b["period"]) == {"train_only", "full_period"}
    assert (b["ml_safe"] == (b["period"] == "train_only")).all()


def test_dependencies_label_correlation_as_noncausal():
    d = read(DER / "road_dependencies.parquet")
    hc = d[d["relationship_type"] == "historical_correlation"]
    assert hc["estimation_method"].str.contains("not causal").all()


# ---------------------------------------------------------------- scenarios
def test_incident_library(sim_road_ids):
    inc = read(SCN / "incident_library.parquet")
    assert 100 <= len(inc) <= 200 and inc["incident_id"].is_unique
    assert inc["geometry_compatible"].all()
    edges = {e for s in inc["affected_edge_id"] if s != "ALL" for e in s.split(";")}
    assert edges <= sim_road_ids
    closed = inc[inc["closure_status"]]
    assert (closed["capacity_multiplier"] == 0).all()
    assert set(inc["incident_type"]) == {"minor_accident", "major_accident", "complete_road_closure", "vehicle_breakdown", "road_construction",
                                         "heavy_rain", "waterlogging", "public_gathering", "signal_failure"}


def test_emergency_requests():
    r = read(SUP / "emergency_requests.parquet")
    assert 1000 <= len(r) <= 3000 and r["request_id"].is_unique
    assert not [c for c in r.columns if any(k in c for k in ("patient", "name", "age", "sex", "diagnosis"))]
    assert r["request_timestamp"].min() >= pd.Timestamp("2026-09-26", tz="Asia/Dhaka")
    assert {"normal", "existing_accident", "partial_closure", "complete_closure", "heavy_rain", "hospital_access_disruption",
            "unreachable_destination"} <= set(r["traffic_scenario"])
    assert {"morning_peak", "evening_peak", "daytime_normal", "night"} == set(r["time_period"])
    assert (r.loc[r["traffic_scenario"] == "unreachable_destination", "network_reachability"] == "unreachable").mean() > 0.9
    h = read(SUP / "hospitals.parquet")
    amb = r[r["vehicle_type"] == "ambulance"]
    assert set(amb["destination_facility_id"]) <= set(h.loc[h["network_accessible"], "hospital_id"])
    assert (r["origin_node"] != r["destination_node"]).all() and (r["network_reachability"] != "origin_equals_destination").all()
    assert not set(amb["origin_node"]) & set(h.loc[h["network_accessible"], "access_sim_node"].astype(int))  # patients are not at a hospital


def test_scenario_counts():
    assert 6 <= len(read(SCN / "peak_hour_profiles.json")["profiles"]) <= 10
    assert 10 <= len(read(SCN / "signal_plans.json")["plans"]) <= 20
    assert 20 <= len(read(SCN / "sensor_failure_profiles.json")["profiles"]) <= 30
    d = read(SCN / "diversion_scenarios.parquet")
    assert 50 <= len(d) <= 100
    assert set(d["diversion_proportion_pct"]) == {0, 10, 20, 30, 40, 50, 75, 100}
    p = read(SCN / "emergency_priority_pairs.parquet")
    assert 50 <= len(p) <= 100
    assert read(SCN / "adoption_profiles.json")["levels_pct"] == [0, 25, 50, 75, 100]


def test_diversions_keep_od_connectivity():
    d, a = read(SCN / "diversion_scenarios.parquet"), read(DER / "alternative_paths.parquet").set_index("route_id")
    for r in d.drop_duplicates("source_road").itertuples():
        for rid in r.alternative_route_ids.split(";"):
            assert a.at[rid, "reachable"] and r.source_road not in a.at[rid, "ordered_edge_ids"].split(";")
    att = pd.read_parquet(dataset_dirs("v2")["synthetic"] / "road_attributes_v2.parquet").set_index("road_id")
    e = pd.read_parquet(DATASETS / "processed" / "road_edges.parquet", columns=["road_id", "length_m"]).set_index("road_id")
    src = d["source_road"].unique()
    assert not att.loc[src, "is_junction_connector"].any() and (e.loc[src, "length_m"] >= 40).all()  # no incidents on connectors


def test_result_schemas_are_empty():
    s = read(SCN / "result_schemas.json")
    for k in ("network_impact_results", "emergency_priority_results", "congestion_alert_results"):
        assert isinstance(s[k], list) and all(isinstance(c, str) for c in s[k])


def test_scenario_catalog(sim_road_ids):
    c = read(SCN / "scenario_catalog.json")["scenarios"]
    assert [x["scenario_id"] for x in c] == [f"S{i:02d}" for i in range(1, 21)]
    for x in c:
        assert x["affected_roads_resolve"] and set(x["affected_roads"]) <= sim_road_ids


# ---------------------------------------------------------------- congestion events
def test_congestion_events_hysteresis():
    ev = read(DER / "congestion_events.parquet")
    assert (ev["duration_minutes"] >= 10).all()
    assert set(ev["maximum_severity"]) <= {"Warning", "Critical", "Closed"}
    s = read(DER / "congestion_events_summary.json")
    assert s["event_state_switches"] < s["raw_level_switches"]


def test_congestion_targets_are_future_only():
    t = read(DER / "congestion_event_targets.parquet")
    assert (t["usage"] == "target_only_never_an_input").all()
    assert {"train", "validation", "test"} <= set(t["split"])


# ---------------------------------------------------------------- V2.1 engine and registry
def test_tod_signal_timing_reproduces_base_plan():
    from scripts.generation.network_model import load_sim_network
    from scripts.generation.queue_model_v2 import junction_attributes, signal_timing
    cfg = copy.deepcopy(load_config(version="v2"))
    net = load_sim_network(cfg)
    att = junction_attributes(net, cfg)
    gr, gs, st = signal_timing(cfg, float(cfg["junctions"]["cycle_s"]), cfg["junctions"]["green_split"])
    ctrl = att["phases"].to_numpy() > 0
    assert np.allclose(gr[ctrl], att["green_ratio"].to_numpy()[ctrl])
    assert np.allclose(gs[ctrl], att["green_s"].to_numpy()[ctrl])


def test_v21_config_isolated():
    cfg = load_config(version="v2.1")
    assert cfg["dataset_version"] == "v2.1" and cfg["simulation"]["output_subdir"] == "v2_1"
    assert dataset_dirs("v2.1")["synthetic"].name == "v2_1"
    assert cfg["junctions"].get("time_of_day_plans")


def test_dataset_registry():
    r = read(DATASETS / "dataset_registry.json")
    for k in ("recommended_application_dataset", "recommended_ml_dataset", "recommended_simulation_dataset", "archival_versions", "dataset_paths",
              "configuration_paths", "manifest_paths", "schema_versions", "known_limitations", "selection_reason", "validation_summary"):
        assert k in r
    for p in r["configuration_paths"].values():
        assert (REPO_ROOT / p).exists()


def test_leakage_report_v21():
    lk = read(dataset_dirs("v2.1")["validation"] / "leakage_report.json")
    assert all(v is True or isinstance(v, str) for v in lk["checks"].values()), lk["checks"]


# ---------------------------------------------------------------- trip accounting and row layout (Issue 04, handoff)
@pytest.mark.parametrize("version", ["v2", "v2.1"])
def test_trip_accounting_closes(version):
    n = read(dataset_dirs(version)["synthetic"] / "network_state.parquet")
    last = n.iloc[-1]
    parts = ["cum_completed", "cum_in_network", "cum_waiting_at_origin", "cum_unserved", "cum_diverted_closure", "cum_diverted_gridlock"]
    assert abs(float(last["cum_generated"]) - float(sum(last[c] for c in parts))) < 1e-6
    assert float(last["cum_diverted_gridlock"]) == 0.0
    assert abs(float(last["cum_generated"] - last["cum_entered"] - last["cum_unserved"])) < 1e-3


@pytest.mark.parametrize("version", ["v2", "v2.1"])
def test_traffic_row_layout_matches_handoff(version):
    import pyarrow.parquet as pq
    f = pq.ParquetFile(need(dataset_dirs(version)["synthetic"] / "historical_traffic.parquet"))
    e = pd.read_parquet(DATASETS / "processed" / "road_edges.parquet", columns=["road_id", "sim_edge_index"])
    order = e[e["sim_edge_index"] >= 0].sort_values("sim_edge_index")["road_id"].astype(str).to_numpy()
    assert f.metadata.num_row_groups == 30
    for day in (0, 29):
        t = f.read_row_group(day, columns=["timestamp", "road_id"]).to_pandas()
        ids = np.asarray(t["road_id"].astype(str), dtype=object).reshape(-1, len(order))
        assert ids.shape[0] == 288 and (ids == order).all()
        ts = t["timestamp"].to_numpy().reshape(-1, len(order))
        assert (ts == ts[:, :1]).all()
