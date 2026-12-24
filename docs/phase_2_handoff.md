# Phase 2 Handoff: data contracts for the backend

This document is for the developer who starts Phase 2. With it, the backend can be built without rediscovering the dataset structure. It describes data that exists; **no API endpoint or backend service exists yet.** Phase 2 starts only after explicit authorisation.

Related: [phase_2_readiness.md](phase_2_readiness.md) (go / no-go), [final_dataset_inventory.md](final_dataset_inventory.md) (every file), [data_dictionary.md](data_dictionary.md) (columns), [dataset_limitations.md](dataset_limitations.md), [architecture.md §13](architecture.md).

## 1. Recommended dataset version

**V2.1** (`datasets/synthetic/v2_1/`), with the limitations in §24. V2 and V1 stay reproducible for comparison. The machine-readable decision is in `datasets/dataset_registry.json` (`recommended_application_dataset`, `recommended_ml_dataset`, `recommended_simulation_dataset`).

## 2. Exact relative dataset paths

| Purpose | Path | In Git |
|---|---|---|
| Road edges (full network, 14,981 directed edges) | `datasets/processed/road_edges.parquet`, `road_edges.geojson` | yes |
| Road nodes (6,267) | `datasets/processed/road_nodes.parquet`, `road_nodes.geojson` | yes |
| Simulated subnetwork geometry (517 edges) | `datasets/processed/sim_edges.geojson` | yes |
| OSM graph | `datasets/raw/osm/dhaka_network.graphml` | yes |
| V2.1 edge attributes (control, connectors, capacity) | `datasets/synthetic/v2_1/road_attributes_v2.parquet` | yes |
| V2.1 signal timing by hour | `datasets/synthetic/v2_1/signal_parameters.parquet` | yes |
| V2.1 traffic history (517 edges × 8,640 intervals) | `datasets/synthetic/v2_1/historical_traffic.parquet` | **no**, rebuilt locally |
| V2.1 features / targets | `datasets/synthetic/v2_1/traffic_features.parquet`, `traffic_targets.parquet` | **no**, rebuilt locally |
| V2.1 network totals per interval | `datasets/synthetic/v2_1/network_state.parquet` | yes |
| OD demand, zones, candidate paths | `datasets/synthetic/v2_1/od_demand.parquet`, `demand_zones.parquet`, `candidate_paths.parquet` | yes |
| Incidents, weather (synthetic) | `datasets/synthetic/v2_1/incidents.parquet`, `weather.parquet` | yes |
| Split | `datasets/synthetic/v2_1/split_manifest.json` | yes |
| Hospitals, emergency facilities | `datasets/supplementary/hospitals.parquet`, `emergency_facilities.parquet` (+ `.geojson`) | yes |
| Restrictions, OSM signals, observed weather | `datasets/supplementary/turn_restrictions.parquet`, `traffic_signals.parquet`, `weather_dhaka_hourly.parquet` | yes |
| Emergency requests and vehicle profiles | `datasets/supplementary/emergency_requests.parquet`, `emergency_vehicle_profiles.json` | yes |
| Derived network | `datasets/derived/{road_adjacency, road_dependencies, road_criticality, alternative_paths, route_overlap, od_connectivity, bottlenecks, intersection_movements, signal_approaches, hospital_access_mapping}.parquet` | yes, unless listed as local-only in the inventory |
| Congestion events and alert targets | `datasets/derived/congestion_events.parquet`, `congestion_event_targets.parquet` | see inventory |
| Scenarios | `datasets/scenarios/scenario_catalog.json`, `incident_library.parquet`, `diversion_scenarios.parquet`, `network_impact_pairs.parquet`, `emergency_priority_pairs.parquet`, `*.json` profiles | yes |
| Feature manifests | `datasets/manifests/feature_inventory.json`, `operational_features.json`, `simulator_features.json` | yes |
| Complete manifest with checksums | `datasets/manifests/complete_dataset_manifest.json` | yes |

Files marked "no" are rebuilt with `python scripts/prepare_data.py --version v2.1 --seed 42` (about 55 minutes on the reference laptop) and checked against the SHA-256 values in the manifest.

## 3. Dataset registry usage

`datasets/dataset_registry.json` is the single entry point. A loader should read it once at startup:

```python
import json, pathlib
REG = json.loads(pathlib.Path("datasets/dataset_registry.json").read_text(encoding="utf-8"))
version = REG["recommended_application_dataset"]            # "v2.1"
syn_dir = pathlib.Path(REG["dataset_paths"][version]["synthetic"])   # datasets/synthetic/v2_1
shared = REG["dataset_paths"]["shared"]                      # road_network, supplementary, derived, scenarios, calibration
config = REG["configuration_paths"][version]                 # config/data_pipeline_v2_1.yaml
```

Never hard-code `v2_1` in services: read the version from the registry, so that a later dataset replaces it with one edit. The registry also lists `schema_versions`, `known_limitations` and `validation_summary`; the health endpoint should expose the version and the validation status.

## 4. Required environment dependencies

Python 3.12 with the pinned packages in `requirements.txt`. `requirements-lock.txt` is the full `pip freeze` of the reference environment. The data layer needs pandas, pyarrow, numpy, networkx, geopandas, shapely and pyproj. FastAPI, Pydantic and Uvicorn are **not installed yet**: Phase 2 adds and pins them.

## 5. Data loading instructions

* Read Parquet with `pyarrow` or `pandas.read_parquet(path, columns=[...])`. **Always pass `columns`**: `historical_traffic.parquet` has 49 or more columns, and loading all of them at float64 needs several GB.
* Use the row groups: each traffic file has 30 row groups, one per day (148,896 rows each). `pyarrow.parquet.ParquetFile(p).read_row_group(day_index, columns=[...])` loads one day.
* Cast float64 to float32 after loading if memory matters. Stored floats are already float32 in the traffic files.
* Timestamps are timezone-aware (`Asia/Dhaka`, +06:00). Keep them aware; never strip the zone.

## 6. Road graph loading instructions

```python
import pandas as pd, networkx as nx
e = pd.read_parquet("datasets/processed/road_edges.parquet",
                    columns=["road_id", "source_node", "target_node", "edge_key", "length_m",
                             "free_flow_time_sec", "capacity_vph", "routable", "in_sim_subnetwork", "sim_edge_index"])
g = nx.MultiDiGraph()
for r in e[e.routable].itertuples(index=False):
    g.add_edge(r.source_node, r.target_node, key=r.edge_key, road_id=r.road_id,
               length=r.length_m, tff=r.free_flow_time_sec, sim=r.sim_edge_index)
```

For routing on the simulated subnetwork, filter `in_sim_subnetwork`. It is strongly connected: 517 edges, 367 nodes, 54.0 km. Turn restrictions are applied as a movement filter at `via_node` (see §17), not by removing edges. Junction connectors (`is_junction_connector` in `road_attributes_v2.parquet`, edges under 25 m inside a junction cluster) stay in the graph for continuity but are excluded from road-level statistics, ML targets and map styling.

## 7. Road identifier definitions

`road_id = "{source_node}_{target_node}_{edge_key}"`, a string. It is stable across V1, V2 and V2.1 because it comes from the OSM graph, not from the simulation. It identifies one **directed** edge: the two directions of a two-way street have different `road_id`s. `osm_way_id` links back to OSM; one way can produce many edges.

## 8. Node identifier definitions

`node_id` (int64) is the OSM node id. `road_nodes.parquet` gives `lat`, `lon`, `street_count`, `highway_tag` (for example `traffic_signals`), `in_sim_subnetwork` and `is_junction`. Junction clusters (`cluster_id` in `road_attributes_v2.parquet` and `junction_cluster_id` in `intersection_movements.parquet`) group OSM nodes that form one physical intersection.

## 9. Edge key definitions

`edge_key` (int) is the OSMnx multigraph key that separates parallel edges between the same two nodes; it is 0 for nearly all edges. `sim_edge_index` (0-516) is the dense array index of the simulated subnetwork; it is −1 for edges outside it. All simulator arrays are indexed by `sim_edge_index`.

## 10. Coordinate systems

Storage and APIs: WGS84 (EPSG:4326), longitude and latitude in degrees. Metric work (distances, snapping, buffers): UTM zone 46N (EPSG:32646). GeoJSON files are in EPSG:4326. Convert with `pyproj.Transformer.from_crs(4326, 32646, always_xy=True)`.

## 11. Unit definitions

| Quantity | Unit | Column suffix or examples |
|---|---|---|
| Length | m | `length_m`, `*_distance_m` |
| Speed | km/h | `avg_speed_kph`, `free_flow_speed_kph`, `true_speed_kph` |
| Time | s | `travel_time_sec`, `signal_delay_sec`, `cycle_s`, `green_s` |
| Flow | vehicles per hour | `flow_vph`, `capacity_vph`, `saturation_flow_vph` |
| Counts per interval | vehicles per 5 min | `vehicle_count_5min`, `inflow_5min` |
| Queue, occupancy | vehicles (average passenger-car equivalent) | `queue_length_vehicles`, `running_vehicles` |
| Rain | mm/h | `rain_intensity`, `precipitation_mm` (hourly total) |
| Time step | 5 min interval; 10 s engine substep | |

## 12. Dataset schemas

Column-level schemas with types and row counts for every file are in `datasets/manifests/complete_dataset_manifest.json` (field `schema`) and in [data_dictionary.md](data_dictionary.md). The core traffic schema:

| Column | Type | Meaning | Operational? |
|---|---|---|---|
| `timestamp` | timestamp, Asia/Dhaka | start of the 5-min interval | key |
| `road_id` | string | directed edge | key |
| `avg_speed_kph` | float32 | observed (sensor-layer) speed, NaN when missing | yes |
| `flow_vph`, `vehicle_count_5min` | float32, int32 | observed flow | yes |
| `travel_time_sec` | float32 | observed travel time | yes |
| `congestion_class` | string | observed five-class label | yes |
| `data_quality_flag`, `observation_age_intervals` | string, int16 | sensor status | yes |
| `incident_active`, `road_closed`, `rain_intensity` | bool, bool, float32 | context | yes |
| `true_speed_kph`, `true_travel_time_sec`, `true_queue_vehicles`, `true_congestion_class` | float32 / string | simulator ground truth | **no**: evaluation only |
| `running_time_sec`, `signal_delay_sec`, `queue_delay_sec` | float32 | decomposition of true travel time | **no** |
| `queue_length_vehicles`, `volume_capacity_ratio`, `occupancy_start_vehicles` | float32 | simulator state | **no** for the operational feature set |

Which columns may be prediction inputs is decided by `datasets/manifests/operational_features.json`, not by this table.

## 13. Sample records

Small CSV samples of every main table are in `datasets/samples/phase16/` (one file per table, a few rows each). Use them for unit tests and for mock API responses before the full files are rebuilt.

## 14. Traffic timestamp lookup

Rows of `historical_traffic.parquet`, `traffic_features.parquet` and `traffic_targets.parquet` are ordered by timestamp, then by `sim_edge_index`. So:

```text
interval  = (timestamp - 2026-09-01T00:00+06:00) / 5 min          # 0 .. 8639
row_index = interval * 517 + sim_edge_index
day_index = interval // 288                                        # row group
row_in_group = (interval % 288) * 517 + sim_edge_index
```

This was checked on the V2 file (every row group reshapes to 288 × 517 with road ids in `sim_edge_index` order). The V2.1 regression tests check the same layout.

## 15. Simulation state representation

The engine (`scripts/generation/queue_model_v2.py`, class `QueueModelV2`) keeps per-edge numpy arrays of length 517: running vehicles (ring buffer over free-flow time), queue, effective capacity, closure flag; per-path demand waiting at origins; signal phase state per controlled approach. One 5-min step = 30 substeps of 10 s. `run_interval(t)` advances one interval and returns the edge statistics that become one block of 517 traffic rows. A snapshot for replay is: interval index, seed, the RNG state, and the arrays listed above. Determinism: the same seed and config give byte-identical outputs (checked by `validate_v2.py --version v2.1`).

## 16. Origin-destination request format

Demand is between 26 zones (18 internal, 8 gateways) in `demand_zones.parquet`. A planned API request:

```json
{"origin": {"lat": 23.7590, "lon": 90.3890}, "destination": {"lat": 23.7780, "lon": 90.4050},
 "departure_time": "2026-09-28T08:30:00+06:00", "strategy": "F", "max_alternatives": 3}
```

The backend snaps each point to the nearest routable node (maximum 400 m) and to its zone for demand statistics. `candidate_paths.parquet` holds 1,680 precomputed zone-pair paths (`road_ids` is a semicolon-separated list in path order); `datasets/derived/alternative_paths.parquet` holds up to 5 diverse alternatives per zone pair with overlap and detour measures.

## 17. Road restriction representation

`datasets/supplementary/turn_restrictions.parquet` has two record kinds:

* `edge_rule`: one-way and access rules from OSM way tags mapped to `road_id`s (499 rows; `mapping_status` says whether the edge is in the simulated network).
* `turn_relation`: OSM `type=restriction` relations (25). `from_edge`, `via_node`, `to_edge` give the movement; `restriction_type` is `no_left_turn`, `no_u_turn`, `only_straight_on` and so on. Only 1 maps to the simulated network; 16 are unresolved and are kept with their reason.

`datasets/derived/intersection_movements.parquet` lists the 772 movements at simulated junctions with `movement_type` (through, left, right, u-turn), `restriction_status` and `is_valid_movement`. A router must reject a movement with `is_valid_movement = false`.

## 18. Signal approach representation

`datasets/derived/signal_approaches.parquet` (73 rows) lists every controlled approach: `road_id`, `cluster_id`, `phases`, `phase_index`, base `cycle_s`, `green_s`, `green_start_s`, `saturation_flow_vph`, and whether the target node carries an OSM `traffic_signals` tag. V2.1 timing changes by hour: `datasets/synthetic/v2_1/signal_parameters.parquet` has one row per approach and hour (`cycle_s`, `green_ratio`, `green_s`, `green_start_s`, `capacity_vph`). Green at time t in the cycle: `(t - green_start_s) mod cycle_s < green_s`. **All timings are assumptions** (`source_type`), not observed signal plans.

## 19. Hospital mapping

`datasets/supplementary/hospitals.parquet` (250 OSM hospitals and clinics) has the snapping result: `access_sim_node`, `snap_distance_m`, `network_accessible`. `datasets/derived/hospital_access_mapping.parquet` (6,500 rows = 250 hospitals × 26 zones) gives free-flow time and network distance from each zone to each hospital. Only hospitals with `network_accessible = true` (90) are valid emergency destinations; the others are more than 500 m from the simulated network or need an access leg over 2 km. `emergency_service_status` comes from the OSM `emergency` tag and is **not verified**.

## 20. Incident configuration

`datasets/scenarios/incident_library.parquet` holds 150 incident templates: `incident_type` (minor_accident, major_accident, complete_road_closure, vehicle_breakdown, road_construction, heavy_rain, waterlogging, public_gathering, signal_failure), `affected_edge_id`, `traffic_period`, `start_minute_of_day`, `duration_minutes`, `capacity_multiplier`, `speed_multiplier`, `closure_status`, `recovery_profile`, and `source_type` for the origin of each parameter. The engine applies an incident as a capacity multiplier on the edge from `start` to `start + duration`; a closure sets capacity to 0 and blocks inflow. The historical incidents of the generation run are in `datasets/synthetic/v2_1/incidents.parquet`.

## 21. Emergency request configuration

`datasets/supplementary/emergency_requests.parquet` (2,000 requests on test days 26-30): request time, origin (zone and node), vehicle class, assigned hospital, reachability under active closures, scenario and period. `emergency_vehicle_profiles.json` gives per-class access and priority eligibility (simulation assumptions). `datasets/scenarios/emergency_priority_pairs.parquet` holds the matched request inputs for E1 / E2 / E3 comparisons.

## 22. Scenario catalog usage

`datasets/scenarios/scenario_catalog.json` lists S01-S20. Each entry gives the purpose, required datasets, strategies to compare, parameters, seeds, metrics and status. A runner takes a scenario id and seed, loads the referenced inputs, and writes results in the format of `datasets/scenarios/result_schemas.json`. Human-readable version: [scenario_catalog.md](scenario_catalog.md).

## 23. Operational ML feature availability

`datasets/manifests/operational_features.json` lists features that a real deployment could have at prediction time (observed speed and flow, lags, same-slot history, calendar, incidents known to the operator, rain). `simulator_features.json` adds simulator-only signals (true queue, utilisation) as an **upper-bound** experiment only. The leakage checks are in `datasets/validation/v2_1/leakage_report.json`, and the frozen baselines (persistence, same-slot history, road average) are in `baseline_metrics.json`. Details: [ml/feature_inventory.md](ml/feature_inventory.md), [ml/ml_dataset_readiness.md](ml/ml_dataset_readiness.md).

## 24. Dataset limitations

All traffic is synthetic. The calibration reference is one DhaTraX dataset: 3 signalized approaches on 3 days. Simulated approach flow is well below the observed level. Capacities, signal timings and most signal locations are estimated. Mixed traffic is one average vehicle. The full list is in [dataset_limitations.md](dataset_limitations.md); the registry's `known_limitations` field gives the short list.

## 25. Memory requirements

Measured with `python scripts/diagnostics/measure_loading.py --version v2.1` (pandas deep memory of the loaded frame; full table in [final_dataset_inventory.md](final_dataset_inventory.md) §Memory): road edges 8.3 MB, nodes 0.6 MB, attributes 0.1 MB, candidate paths 1.4 MB, alternative paths 1.9 MB, dependencies 1.5 MB, hospitals 0.1 MB, so the static tables need about 15 MB; one day of traffic with 10 columns 10.2 MB; the full 30-day traffic table with 10 columns 306 MB; one day of features with all columns 20.8 MB. Loading every column of the traffic file at once is not needed by any planned service.

## 26. Expected data loading performance

Measured on the development laptop (8 cores, 16 GB; best of 3 warm reads, the 30-day read once): every static table loads in 0.003-0.009 s; one day of traffic (one row group, 10 columns) in 0.015 s; the full 30-day history with 10 columns in 0.18 s; one day of features in 0.020 s. A first run while simulation jobs were active took about twice as long (0.37 s for the full history). A service should load the static data at startup and read traffic by row group; the full history fits in memory if a module needs it.

## 27. Required future backend modules

| Module | Reads | Purpose |
|---|---|---|
| `data.registry` | `dataset_registry.json`, manifest | resolve paths, expose version and checksums |
| `graph` | road edges and nodes, restrictions, movements | routable graph, snapping |
| `state` | traffic history (replay) or the engine (live) | current edge states |
| `simulation` | V2.1 config, scenario catalog, incident library | step, pause, reset, replay |
| `prediction` | operational features | forecasts with baselines as fallback |
| `routing` | graph, state, predictions, alternatives | strategies A-F, E1-E3 |
| `alerts` | predictions, congestion events | alert levels with hysteresis |
| `impact` | dependencies, adjacency, diversion scenarios | network impact analysis |
| `emergency` | hospitals, access mapping, requests, signal approaches | emergency routing and probes |
| `analytics` | results in `result_schemas.json` format | metrics, export |

## 28. Proposed API response structures

```json
// GET /api/network/edges?version=v2.1  (one item)
{"road_id": "10013687604_364972329_0", "sim_edge_index": 0, "length_m": 41.2, "road_type": "primary",
 "is_junction_connector": false, "control_type": "potentially_signalized", "geometry": {"type": "LineString", "coordinates": [[90.38, 23.77], [90.381, 23.771]]}}

// GET /api/traffic?timestamp=2026-09-28T08:30:00+06:00  (one item)
{"road_id": "...", "timestamp": "2026-09-28T08:30:00+06:00", "speed_kph": 7.4, "flow_vph": 260,
 "congestion_class": "heavy", "observed": true, "observation_age_intervals": 0, "data_source": "synthetic_queue_model_v2_1"}

// POST /api/routes  (response)
{"strategy": "F", "routes": [{"route_type": "cooperative", "road_ids": ["..."], "length_m": 4210, "eta_s": 1180,
  "detour_vs_fastest_pct": 6.1, "fairness_ok": true, "explanation": ["avoids queue on ..."]}],
 "graph": "sim_subnetwork", "dataset_version": "v2.1"}

// GET /api/alerts  (one item)
{"road_id": "...", "level": "Warning", "horizon_min": 15, "probability": 0.62, "issued_at": "...", "model": "persistence"}
```

The numbers above are illustrative field formats, not results. The final contracts go in [api_specification.md](api_specification.md) during Phase 2.

## 29. Suggested implementation order

1. `data.registry` and a health endpoint that reports the dataset version and validation status.
2. `graph`: load edges and nodes, build the simulated and full graphs, snapping, and restriction-aware movement checks.
3. Network and traffic replay endpoints (read stored V2.1 traffic by timestamp).
4. Routing strategies A and B on the replayed state, then alternatives from `alternative_paths.parquet`.
5. Incident create/clear against the replay (router side only).
6. Wrap `QueueModelV2` as a steppable engine with reset and seed (Phase 3).
7. Prediction baselines served from `baseline_metrics.json` logic (Phase 4 trains models).

## 30. Acceptance tests for the first backend milestone

1. The registry loads, and the health endpoint returns `dataset_version = "v2.1"` and the validation status.
2. The graph has 517 simulated edges, 367 nodes, and is strongly connected; every `road_id` in the traffic file exists in `road_edges.parquet`.
3. The traffic lookup returns 517 rows for every valid timestamp; the row for (t, road) equals `row_index = interval × 517 + sim_edge_index` in the Parquet file.
4. A point more than 400 m from the network is rejected with a clear error; a valid point snaps to a node.
5. Strategy A and B routes exist for every zone pair in `candidate_paths.parquet`, and no route uses a closed edge or an invalid movement.
6. `true_*` and other simulator-only columns never appear in a public response.
7. Every response carries `dataset_version` and a `synthetic` data-source label.
8. The tests run offline from repository files plus the locally rebuilt Parquet files.
