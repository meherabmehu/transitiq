# Data Dictionary

Units: length **m**, speed **km/h**, time **s**, flow **veh/h**, counts **vehicles per 5-min interval**, rain **mm/h**. Timestamps are timezone-aware **Asia/Dhaka (UTC+06:00)** and mark the **start** of each 5-minute interval. Missing values are stored as null (Parquet) or empty (CSV), never as infinity.

## 1. `datasets/processed/road_edges.parquet` (GeoParquet, 14,981 rows; WGS84)

| Column | Type | Description |
|---|---|---|
| road_id | string | Stable directed edge id `"{source_node}_{target_node}_{edge_key}"` |
| source_node / target_node | int64 | OSM node ids |
| edge_key | int32 | OSMnx parallel-edge key |
| osm_way_id / osm_way_ids | int64 / string | First / all OSM way ids merged by topology simplification |
| road_name | string | OSM `name` (Bengali or English as tagged; merged names joined with " / ") |
| highway_raw / highway_class / road_type | string | Raw tag(s); most important class (`road_type` = `highway_class`) |
| length_m | float | OSMnx great-circle length |
| length_projected_m | float | Planar length in UTM 46N (EPSG:32646), for verification |
| oneway, reversed | bool | OSM oneway; OSMnx reversed-direction flag |
| lanes_osm, maxspeed_osm_kph | float | Parsed OSM values (null when missing) |
| access, surface, junction | string | OSM tags |
| is_bridge, is_tunnel | bool | OSM bridge / tunnel |
| is_restricted, routable | bool | Access in {no, private, delivery, agricultural, forestry, emergency} -> not routable |
| lanes | int | **Directional** lanes used by the model |
| lanes_original, lanes_imputed, lanes_method | float, bool, string | Provenance |
| free_flow_speed_kph, maxspeed_original_kph, speed_imputed, speed_method | | Estimated free-flow speed and provenance |
| capacity_per_lane_vph, capacity_vph, capacity_method, capacity_imputed | | Directional discharge capacity |
| free_flow_time_sec | float | length_m / (free_flow_speed_kph / 3.6) |
| storage_capacity_veh | float | max(min_storage, length x lanes / jam_spacing) |
| attribute_quality, attribute_source | string | `estimated` or `partial_osm`; parameter source |
| in_sim_subnetwork, sim_edge_index | bool, int32 | Membership and contiguous index (0..516) in the simulation subnetwork; -1 otherwise |
| geometry | LineString | WGS84 |

`road_capacity.parquet` repeats the attribute and provenance columns. `road_edges.geojson` and `sim_edges.geojson` hold web-ready subsets. `road_nodes.*` columns: node_id, lat, lon, street_count, highway_tag, in_sim_subnetwork, is_junction (street_count ≥ 3), geometry.

## 2. `datasets/synthetic/historical_traffic.parquet` (4,466,880 rows = 517 roads x 8,640 intervals)

**Observable** columns may be null (sensor missing, outage, closure). **Simulator-internal** columns are complete ground truth for validation only and must never be model features.

| Column | Type | Kind | Description |
|---|---|---|---|
| timestamp | timestamp[ns, Asia/Dhaka] | key | Interval start |
| road_id, source_node, target_node, edge_key | | key | Edge identity |
| road_type, length_m, lanes, free_flow_speed_kph, capacity_vph, free_flow_time_sec | | static | From road_edges |
| effective_capacity_vph | float32 | context | capacity x incident multiplier x rain multiplier; 0 when closed |
| vehicle_count_5min | Int32 | observable | Detector count of vehicles leaving the edge (with ±5 % noise) |
| flow_vph | float32 | observable | vehicle_count_5min x 12 |
| avg_speed_kph | float32 | observable | length / travel time x 3.6, with ±3 % noise; null when closed or missing |
| travel_time_sec | float32 | observable | length / avg_speed (consistent with speed) |
| volume_capacity_ratio | float32 | observable | flow_vph / effective_capacity_vph (capacity utilisation) |
| queue_length_vehicles | float32 | observable | Queued vehicles at interval end |
| congestion_level | Int8 | observable | speed/free-flow ratio: 0 ≥ 0.75, 1 [0.50, 0.75), 2 [0.30, 0.50), 3 < 0.30 |
| inflow_5min, outflow_5min | float32 | internal | Vehicles entering / leaving (fluid, fractional) |
| occupancy_start_vehicles, running_vehicles, true_queue_vehicles | float32 | internal | Stock at start; running and queued at end |
| hour, minute, day_of_week (0 = Monday), is_weekend, is_peak_hour | | calendar | Peaks 08-11 and 16-20 |
| rain_intensity | float32 | context | mm/h, network-wide, synthetic |
| incident_active, incident_type, road_closed | bool, string, bool | context | Active synthetic incident on this edge |
| data_quality_flag | string | quality | ok, missing_random, sensor_outage, road_closed |
| data_source | string | provenance | `synthetic_queue_model_v1` |
| simulation_seed, scenario_id | int32, string | provenance | 42, `historical_baseline` |

Conservation: `occupancy_start + inflow - outflow = running + true_queue` per row; next row's `occupancy_start` equals this row's end stock.

## 3. Other synthetic tables

| File | Key columns |
|---|---|
| `od_demand.parquet` (1,953,369 rows, non-zero only) | timestamp, origin_zone, destination_zone, expected_trips (Poisson mean), realized_trips |
| `demand_zones.parquet` (26) | zone_id (Z00-Z17 internal, G00-G07 gateway), zone_type, node_id, loading_nodes (";"-separated), n_loading_nodes, loading_capacity_vph, lat, lon, x, y (UTM), residential/commercial/education/health/hub scores (OSM counts), production_weight, attraction_weight, weight_source |
| `demand_events.parquet` | day, event_type (special_event / demand_surge), zone_row, zone_id, start/end_interval, multiplier |
| `incidents.parquet` (88) | incident_id, incident_type, sim_edge_index, road_id, start_time, end_time, duration_min, capacity_multiplier, road_closed, known_in_advance (true only for road_works), scenario_id, simulation_seed |
| `weather.parquet` | timestamp, rain_intensity_mm_h |
| `network_state.parquet` | timestamp, trips_generated_interval, cumulative counters cum_generated / entered / completed / diverted_closure / diverted_gridlock / unserved / waiting_at_origin / in_network, rain_intensity, active_incidents |
| `candidate_paths.parquet` (1,680) | path_id, origin_zone, destination_zone, rank, free_flow_time_sec, n_edges, road_ids (";"-separated) |

## 4. ML tables (`traffic_features.parquet`, `traffic_targets.parquet`)

Keys: timestamp, road_id (same row order as historical_traffic).

| Feature | Definition (all causal: uses times ≤ t) |
|---|---|
| speed_kph, speed_ratio, flow_vph, queue_vehicles, capacity_utilization | Current observation (null if missing) |
| speed_lag_5min / 10min / 15min, flow_lag_5min | Same road, t-1 / t-2 / t-3 intervals |
| speed_roll_mean_15min / 60min | NaN-aware mean over [t-2, t] / [t-11, t] |
| speed_hist_same_slot | Mean of the same time slot on strictly earlier days of the same day type |
| upstream_speed_ratio_mean, downstream_speed_ratio_mean, downstream_queue_mean | NaN-aware means over adjacent edges (U-turn reverse edge excluded) |
| incident_active, road_closed, rain_intensity | Known current conditions |
| is_observation_missing | 1 if the current observation is missing (not closed) |
| hour_sin, hour_cos, day_of_week, is_weekend, is_peak_hour | Calendar |
| road_type_code, free_flow_speed_kph, capacity_vph, lanes, length_m | Static |

| Target | Definition |
|---|---|
| target_speed_5min / 15min / 30min | avg_speed_kph of the same road at t+1 / t+3 / t+6 |
| target_travel_time_15min | travel_time_sec at t+3 |
| target_congestion_15min | congestion_level at t+3 |

Targets are null when the future observation is missing, the road is closed, or t+h is beyond the dataset. The split is defined in `split_manifest.json`.

## 5. Scenario files (`simulation/scenarios/SXX_*.yaml`)

scenario_id, name, description, scenario_level (`generator` or `strategy_evaluation`), seed, start_date, days, interval_minutes, initial_conditions, status, demand {demand_multiplier, zone_events}, incident {type, start, end, road_ids, road_names, capacity_multiplier}, generator_overrides, expected_behavior, evaluation_metrics, strategy_parameters (S09-S12), selection_basis.

## 6. Dataset V2 (`datasets/synthetic/v2/`, Phase 1.5)

V2 keeps every V1 column name and meaning, so V1 code reads V2 tables. The differences are listed below. The
machine-readable dictionary is `datasets/synthetic/v2/data_dictionary.json`. V1 files are unchanged.

| Change | Column(s) | Description |
|---|---|---|
| meaning changed | `capacity_vph` | V2 average capacity: saturation flow × lanes × green ratio (signals), × 0.75 (unsignalized approach) or × 0.85 (midblock) |
| meaning changed | `avg_speed_kph`, `travel_time_sec` | based on the Little's-law experienced travel time, which includes signal and queue delay (V1: density-scaled running time plus queue ÷ outflow) |
| meaning changed | `data_source` | `synthetic_queue_model_v2` |
| new, observable | `observation_age_intervals` (int16) | intervals since the last valid observation (0 = observed now); carried across days |
| new, observable | `congestion_class` (string) | free ≥ 0.75 > light ≥ 0.50 > moderate ≥ 0.30 > heavy ≥ 0.15 > severe (speed / free-flow speed; standstill → severe); `closed`; `unknown` (missing) |
| new, ground truth | `true_speed_kph`, `true_travel_time_sec`, `true_travel_time_index` | noise-free simulator values |
| new, ground truth | `running_time_sec`, `signal_delay_sec`, `queue_delay_sec` | decomposition; their sum equals `true_travel_time_sec` (signal delay = Webster d1, capped) |
| new, ground truth | `true_standstill`, `true_congestion_class` | standstill: edge ≥ 90 % full and discharging < 10 % of capacity |
| new, static | `is_junction_connector`, `control_type` | edge < 25 m inside a junction; signalized / potentially_signalized (inferred) / unsignalized / midblock / junction_connector |

`congestion_level` (V1 four-level definition) is kept in V2 for comparability.

**V2 companion files**

| File | Description |
|---|---|
| `road_attributes_v2.parquet` (517) | road_id, sim_edge_index, cluster_id, is_junction_connector, control_type, control_source (`osm_traffic_signals_tag`, `inferred_from_topology`, `geometry`), n_major_approaches, phases, phase_index, green_ratio, cycle_s, green_s, green_start_s, saturation_flow_vph, discharge_rate_vph, capacity_v2_vph, capacity_v1_vph, capacity_uncertainty_low/high_vph, capacity_method, storage_v2_veh, storage_v1_veh, configuration_version |
| `generation_config.json` | full resolved V2 configuration and its SHA-256 |
| `data_dictionary.json`, `dataset_manifest.json` | machine-readable dictionary; checksums and provenance |
| other tables | same schema as V1 (`od_demand`, `incidents`, `weather`, `network_state`, `demand_zones`, `demand_events`, `candidate_paths`) |

**V2 ML tables**

- Features: the V1 features (with `capacity_vph` = V2 capacity), plus `observation_age_intervals`, `control_type_code`
  (0 connector, 1 midblock, 2 unsignalized, 3 potentially signalized, 4 signalized) and `is_junction_connector`.
- Targets: the V1 targets, plus `target_congestion_class_15min` (0–4, null for closed or unknown) and
  `target_true_speed_15min` (noise-free; evaluation only).
- `split_manifest.json` lists the derived targets and the columns excluded from features.

## 7. Phase 1.6 tables

Machine-readable schemas (column types, units, null counts) are in each version's `data_dictionary.json` and in
`datasets/manifests/complete_dataset_manifest.json`. Join keys: `road_id` = `"{u}_{v}_{key}"` of the OSM graph;
`sim_edge_index` (0-516) for simulated edges, -1 elsewhere; node ids are OSM node ids. Path columns
(`ordered_edge_ids`, `road_ids`) are `;`-separated `road_id` lists.

### 7.1 Dataset V2.1 (`datasets/synthetic/v2_1/`)

Same tables and columns as V2 (§6), generated with the V2.1 configuration (`config/data_pipeline_v2_1.yaml`), plus:

| Table | Rows | Content |
|---|---|---|
| `signal_parameters.parquet` | 1,752 (73 approaches × 24 h) | `road_id`, `sim_edge_index`, `hour`, `cycle_s`, `green_ratio`, `green_s`, `green_start_s`, `capacity_vph`, `source_type` (assumed timing) |

### 7.2 Supplementary data (`datasets/supplementary/`, real OSM / Open-Meteo unless stated)

| Table | Rows | Key columns |
|---|---|---|
| `hospitals.parquet` / `.geojson` | 250 | `hospital_id`, OSM id, names (bn/en), coordinates, `emergency_tag`, snapping (`nearest_sim_node`, `sim_edge_distance_m`, `network_distance_m`, `access_sim_node`), `network_accessible`, `verification_status`, `license` |
| `emergency_facilities.parquet` / `.geojson` | 95 | as hospitals, `facility_type` ∈ police, hospital, fire_station |
| `traffic_signals.parquet` | 79 | `signal_id`, `osm_node_id`, `signal_kind` (junction / crossing), OSM tags, network membership, `matched_sim_junction`, `matched_sim_cluster_id` (30 m rule) |
| `turn_restrictions.parquet` | 524 | `record_kind` (edge rule / turn relation), `from_edge`, `via_node`, `to_edge`, `restriction_type`, `vehicle_type`, `except`, `condition`, `mapping_status` (mapped sim / full network only / unresolved reason) |
| `weather_dhaka_hourly.parquet` | 4,392 | `timestamp` (Asia/Dhaka), `precipitation_mm`, `rain_mm`, `weather_code_wmo`, `temperature_2m_c`, grid point, `use` |
| `emergency_requests.parquet` | 2,000 | **synthetic**: `request_id`, `vehicle_type`, `origin_node`, destination facility and node, `request_timestamp`, `time_period`, `traffic_scenario`, `network_reachability`, free-flow times, `seed`, `data_classification`, `personal_data` (always none) |
| `emergency_vehicle_profiles.json` | 3 profiles | simulation-only assumptions (size in PCU, road access, priority eligibility) |

### 7.3 Derived network (`datasets/derived/`)

| Table | Rows | Content |
|---|---|---|
| `road_adjacency.parquet` | 1,544 | `road_id` → `neighbor_road_id` through `connection_node`; up/downstream, `movement_type`, `turn_angle_deg`, validity, restriction status |
| `intersection_movements.parquet` | 772 | one row per from→to movement at a node: type, angle, connector flags, junction cluster, control type, restriction status |
| `signal_approaches.parquet` | 73 | signal-controlled approaches with cluster, control source (OSM / inferred), phase, cycle, green, saturation flow, capacity, OSM-tag match |
| `road_dependencies.parquet` | 7,480 | `source_road`, `affected_road`, `relationship_type` (upstream / downstream structural, historical correlation), `hop_distance`, `shared_path_ratio`, `dependency_score`, `estimation_method` |
| `road_criticality.parquet` | 517 | betweenness (unweighted and free-flow-time weighted), OD pairs using, mean detour, disconnected pairs, hospital paths using, train-period usage and bottleneck frequency |
| `alternative_paths.parquet` | 1,931 | per OD: `route_id`, `route_rank`, `route_source`, `ordered_edge_ids`, distance, free-flow time, detour ratio, overlap, `restriction_status`, `reachable` |
| `route_overlap.parquet` | 2,320 | pairwise overlap of routes of an OD (Jaccard on edges, shared length) |
| `od_connectivity.parquet` | 3,569 | zone / emergency origin → zone / hospital: reachability, free-flow time, number of alternatives, worst single-closure detour, `disconnected_by_a_single_closure` |
| `hospital_access_mapping.parquet` | 6,500 | hospital × zone: access node, accessibility, reachability, free-flow time, distances |
| `bottlenecks.parquet` | 1,506 | per road (or junction) and period: utilization, persistent queue share, delay, queue, standstill share, `bottleneck_score`, `is_bottleneck_top10pct`, `ml_safe` |
| `congestion_events.parquet` | 2,909 | one row per hysteresis event: start, end, duration, maximum severity, minimum speed (ratio), maximum queue, incident association, recovery |
| `congestion_event_targets.parquet` | 2,911,680 | future alert labels per road and interval (`congestion_within_5/15/30min`, onset, recovery, levels). **Targets only, never model inputs** |

### 7.4 Scenarios (`datasets/scenarios/`, synthetic)

| File | Rows | Content |
|---|---|---|
| `scenario_catalog.json` | 20 | scenarios S01-S20 with start time, duration, datasets, metrics and labelled hypotheses ([scenario_catalog.md](scenario_catalog.md)) |
| `incident_library.parquet` | 150 | incident type, affected edge, start, duration, severity, capacity and speed multipliers, recovery profile, seed, parameter source |
| `diversion_scenarios.parquet` | 80 | source road, alternative road, affected OD pairs, diversion percentage, window, incident context, connectivity check |
| `network_impact_pairs.parquet` | 70 | reference vs intervention configurations with identical demand, seed, initial conditions and incidents; measurement windows |
| `emergency_priority_pairs.parquet` | 100 | E1/E2/E3 comparison pairs on identical traffic states |
| `signal_plans.json`, `peak_hour_profiles.json`, `weather_profiles.json`, `sensor_failure_profiles.json`, `adoption_profiles.json`, `special_events.json` | - | scenario parameters (assumptions, labelled) |
| `result_schemas.json` | - | output schemas for Phase 2 experiment results |
