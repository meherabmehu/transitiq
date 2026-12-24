# Frontend Product Plan (planned, not implemented)

Status: **specification only.** No frontend code exists. The pages are built in Phase 6 at the earliest. Every dataset path below is a file that exists after Phase 1.6 (see [final_dataset_inventory.md](final_dataset_inventory.md)). Every backend service is a **future** module (see [phase_2_handoff.md](phase_2_handoff.md)).

Stack (planned): React, TypeScript, Vite, Tailwind CSS, shadcn/ui, MapLibre GL JS, Recharts, and optionally Deck.gl for dense layers. The map base is the OSM-derived `datasets/processed/road_edges.geojson` for display and `sim_edges.geojson` for the simulated subnetwork. No third-party tile key is needed: either an offline vector style or plain line layers on a blank background.

Shared conventions for all pages:

* Every number derived from the synthetic V2.1 dataset carries a visible "synthetic" badge. DhaTraX values are labelled "DhaTraX (observed, 3 sites, April 2026)".
* Time is shown in Asia/Dhaka. The simulation clock and the wall clock are never mixed.
* Congestion colours use the five levels from [congestion_alert_methodology.md](research/congestion_alert_methodology.md): Normal, Watch, Warning, Critical, Closed, plus grey for Unknown (sensor missing).
* Global empty state: "No simulation running. Start a scenario or load a replay." Global failure state: an "API unreachable" banner, keeping the last good frame with its timestamp. Nothing is silently refreshed with stale data.

## Page 1: Traffic Command Center

| Item | Specification |
|---|---|
| Purpose | One-screen overview of the network state, for an operator and as the demo opening view |
| Required datasets | `datasets/synthetic/v2_1/historical_traffic.parquet` (replay), `datasets/processed/sim_edges.geojson`, `datasets/synthetic/v2_1/incidents.parquet`, `datasets/supplementary/emergency_requests.parquet`, `datasets/derived/congestion_events.parquet` |
| Future backend services | Simulation engine (step / replay), traffic state store, prediction service, alert service, WebSocket `/ws/traffic` |
| Expected data fields | per edge: `road_id`, `sim_edge_index`, `speed_kmh`, `flow_vph`, `queue_veh`, `congestion_level`, `incident_active`, `observed`; network: active vehicles, mean speed, congestion index (share of edge-km at Warning or above), completed / unfinished trips; alerts: `road_id`, `level`, `horizon_min`, `confidence` |
| User interactions | Pan and zoom the map; click an edge for its time series; toggle layers (speed, predicted congestion, incidents, emergency requests); pick a scenario and time |
| Empty state | Map with the network in grey and "No frame received" |
| Failure state | Banner showing the age of the last frame; edges whose sensor is missing in grey (Unknown), never interpolated without a label |
| Demonstration purpose | Shows that the system sees the whole network, not a single route |

## Page 2: Intelligent Route Planner

| Item | Specification |
|---|---|
| Purpose | Compare route options for one origin-destination pair |
| Required datasets | `datasets/processed/road_edges.parquet`, `datasets/synthetic/v2_1/candidate_paths.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/supplementary/turn_restrictions.parquet`, current or replayed traffic state |
| Future backend services | Routing engine (time-dependent Dijkstra / A* over the restriction-aware graph), coordinator (marginal cost and fairness), prediction service |
| Expected data fields | per route: `route_type` (fastest / balanced / cooperative / alternative), `edge_ids`, `length_m`, `eta_s`, `eta_p10_s`, `eta_p90_s`, `detour_vs_fastest_pct`, `fairness_ok`, `explanation` (top contributing edges and the reason in plain words) |
| User interactions | Click or search origin and destination (snapped to the network, maximum 400 m); choose a departure time; select a route to highlight it; open an explanation |
| Empty state | "Choose an origin and a destination" |
| Failure state | Snap failure: "Point is more than 400 m from a routable road". No route: the reason (closure, restriction, disconnected). Prediction unavailable: fall back to current travel times, with a badge |
| Demonstration purpose | Shows the trade-off between personal and system travel time, and the fairness cap |

## Page 3: Predictive Traffic Intelligence

| Item | Specification |
|---|---|
| Purpose | Show forecasts at +5, +15 and +30 minutes with their uncertainty |
| Required datasets | `datasets/synthetic/v2_1/traffic_features.parquet` (only the columns in `datasets/manifests/operational_features.json`, see [ml/feature_inventory.md](ml/feature_inventory.md)), `datasets/derived/congestion_event_targets.parquet` (evaluation only), `datasets/validation/v2_1/baseline_metrics.json` |
| Future backend services | Prediction service (baselines first, then a trained model), alert service |
| Expected data fields | per edge and horizon: `pred_speed_kmh`, `pred_interval_low`, `pred_interval_high`, `pred_level`, `alert_level`, `model_name`, `feature_coverage`; global: the model's held-out MAE next to the persistence MAE |
| User interactions | Time slider (current, +5, +15, +30); click an edge for its forecast and its history; filter alerts by level |
| Empty state | "No model loaded: showing persistence baseline" |
| Failure state | Missing input features: that edge is shown as Unknown with the reason; the model never runs on partial input without a flag |
| Demonstration purpose | Shows prediction that is honest about uncertainty and compared with simple baselines |

## Page 4: Network Impact Lab

| Item | Specification |
|---|---|
| Purpose | What happens to the rest of the network when traffic is diverted from one road |
| Required datasets | `datasets/scenarios/diversion_scenarios.parquet`, `datasets/scenarios/network_impact_pairs.parquet`, `datasets/derived/road_dependencies.parquet`, `datasets/derived/road_adjacency.parquet`, `datasets/scenarios/pilots/network_impact_pilot_results.parquet` (pilot only) |
| Future backend services | Simulation engine with a diversion controller, impact analytics |
| Expected data fields | `source_road_id`, `diversion_pct`, per affected edge: `delta_speed_kmh`, `delta_queue_veh`, `hops_from_source`, `impact_type` (direct / indirect); network: `delta_tstt_veh_h`, `secondary_congestion_edges`, `recovery_min` |
| User interactions | Pick a road; slide the diversion percentage (0-100 %); run; switch the heatmap between before, after and difference |
| Empty state | "Select a road to divert from" |
| Failure state | The run did not finish in the time limit: show a partial result marked as incomplete. No alternative path exists: explain that the road is a bridge in the graph |
| Demonstration purpose | Shows the core research claim: one diversion changes travel times well beyond the diverted road |

## Page 5: Digital Twin Simulator

| Item | Specification |
|---|---|
| Purpose | Side-by-side replay of traditional routing and TransitIQ routing under identical conditions |
| Required datasets | `datasets/scenarios/scenario_catalog.json`, `datasets/scenarios/adoption_profiles.json`, `datasets/synthetic/v2_1/od_demand.parquet`, `datasets/scenarios/incident_library.parquet` |
| Future backend services | Two simulation engine instances with the same seed, demand draws, incidents and initial state; experiment runner |
| Expected data fields | per frame and side: edge states (as on page 1), simulation time, KPIs (TSTT so far, mean travel time, completed, unfinished, maximum queue) |
| User interactions | Choose a scenario and a strategy pair (for example B against E); start, pause, step, reset, replay; synchronized pan and zoom |
| Empty state | "Choose a scenario" |
| Failure state | One side falls behind: both pause, and a notice explains why. A different seed or demand is refused, because the comparison would no longer be matched |
| Demonstration purpose | Shows that the comparison is fair: same demand, same incidents, same seeds |

## Page 6: Emergency Response

| Item | Specification |
|---|---|
| Purpose | Compare emergency vehicle response under normal routing, emergency-aware routing and a simulated signal-priority corridor |
| Required datasets | `datasets/supplementary/emergency_requests.parquet`, `datasets/supplementary/hospitals.parquet`, `datasets/derived/hospital_access_mapping.parquet`, `datasets/supplementary/emergency_vehicle_profiles.json`, `datasets/derived/signal_approaches.parquet`, `datasets/scenarios/emergency_priority_pairs.parquet` |
| Future backend services | Routing engine (emergency profile), simulation engine with an emergency probe and signal pre-emption (E3), analytics |
| Expected data fields | `request_id`, origin, `hospital_id`, `strategy` (E1 / E2 / E3), `response_time_s`, `arrival_time_s`, `waiting_s`, `general_traffic_delay_veh_h`, `recovery_min`, `unserved` |
| User interactions | Select a request or click an origin; choose a hospital (nearest by network time by default); run E1, E2 and E3; replay |
| Empty state | "Select an emergency request" |
| Failure state | Hospital unreachable (closure): show the next reachable hospital and the reason. E3 not available without an active simulation: say so |
| Demonstration purpose | Shows faster emergency response and the cost it imposes on other traffic. Signal priority is **simulated**: no real signal is controlled |

## Page 7: Incident Management

| Item | Specification |
|---|---|
| Purpose | Create, monitor and clear incidents |
| Required datasets | `datasets/scenarios/incident_library.parquet` (templates for accident, closure, construction, breakdown, waterlogging, signal failure and capacity reduction), `datasets/derived/road_criticality.parquet`, `datasets/derived/bottlenecks.parquet` |
| Future backend services | Incident service (REST, admin token), simulation engine, router (closed edges excluded immediately), alert service |
| Expected data fields | `incident_id`, `road_id`, `type`, `capacity_multiplier`, `start`, `planned_duration_min`, `status`; monitoring: queue on the affected and neighbouring edges, `recovery_min` once the incident is cleared |
| User interactions | Click a road, choose a type from the template list, set the duration, submit; clear an incident; watch recovery |
| Empty state | "No active incidents" |
| Failure state | Invalid road or no admin token: the request is refused with the reason. An incident on a road outside the simulated subnetwork is refused: the simulator cannot represent it |
| Demonstration purpose | Shows how the system reacts, and how long the network takes to recover |

## Page 8: Analytics and Research

| Item | Specification |
|---|---|
| Purpose | Datasets, statistics and every measured experiment result, downloadable |
| Required datasets | `datasets/dataset_registry.json`, `datasets/manifests/complete_dataset_manifest.json`, `datasets/calibration/comparisons/v1_v2_v2_1.json`, `datasets/validation/v2_1/*.json`, future `experiments/results/*` |
| Future backend services | Analytics API (read-only), experiment result store (SQLite) |
| Expected data fields | dataset version, row counts, checksums, limitations; traffic statistics; per strategy and scenario: the metrics of [evaluation.md](evaluation.md) with mean, standard deviation and 95 % CI across seeds; prediction MAE / RMSE / F1; fairness metrics; emergency results |
| User interactions | Filter by scenario, strategy and seed; compare two strategies; download CSV or JSON |
| Empty state | Before any experiment: "No experiment results yet. Planned metrics are listed in the evaluation design." **No placeholder numbers** |
| Failure state | Missing result file: show which run is missing |
| Demonstration purpose | Shows judges that every claim can be traced to a stored result and its seed |
