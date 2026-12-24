# Frontend page → backend capability mapping

> **Phase 2A record.** The statuses below describe the Phase 2A foundation (most domains answered 501).
> For the implemented Phase 2B API use [`../../docs/frontend_integration/README.md`](../../docs/frontend_integration/README.md)
> and the traceability matrix [`../../docs/requirements_traceability.md`](../../docs/requirements_traceability.md).

Sources: the 8 pages of `docs/frontend_product_plan.md` and the feature IDs **F01–F24** of
`docs/feature_dataset_matrix.md`. Both are uncommitted Phase 1.6 files at the time of
writing (read from the Phase 1.6 working tree, not copied here). This mapping uses the
F01–F24 matrix, not the older F1–F10 list of the committed `docs/requirements_traceability.md`.
Dataset paths are quoted from those documents as **provisional** references; no contract
in this backend is bound to their columns yet.

Status legend:

* **implemented infrastructure**: works and is tested now.
* **provisional contract**: endpoint and Pydantic contract exist, validation runs, the service answers 501 `NOT_IMPLEMENTED`.
* **not implemented**: no endpoint yet; Phase 2B decides the contract.

All `/api/v1` paths. WS = WebSocket.

## Cross-cutting (every page)

| Capability | Endpoint | Status | Dataset dependency | Phase 2B dependency |
|---|---|---|---|---|
| API reachability / stale banner | `GET /health/live`, `GET /api/health` | implemented infrastructure | none | none |
| Component readiness | `GET /health/ready` | implemented infrastructure (registry presence only) | `datasets/dataset_registry.json` (existence) | dataset loader to report the dataset version and validation status |
| Service availability | `GET /system/services` | implemented infrastructure | none | services switch to `available` when registered |
| Error envelope, request ids, rate limit | all | implemented infrastructure | none | none |
| Real-time transport | WS `/ws`, `/ws/{channel}` | implemented infrastructure (test events only) | none | publishers for real events |
| Operator metrics | `GET /system/metrics` | implemented infrastructure (request metrics only) | none | routing/prediction latency, dataset freshness listed as `not_available` |

## Page 1: Traffic Command Center

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| Network map geometry | `GET /network?scope=sim\|full` | provisional contract | `datasets/processed/sim_edges.geojson`, `road_edges.*` | dataset loader, graph service | F01 |
| Current edge states with freshness | `GET /traffic` | provisional contract | `datasets/synthetic/v2_1/historical_traffic.parquet` (replay) | traffic state store, simulation service | F02, F16, F21 |
| Live frames | WS `/ws/traffic` | implemented infrastructure; frames not implemented | same | simulation service publishing `frame` events | F02, F21 |
| Active alerts | `GET /alerts`, WS `/ws/alerts` | provisional contract | `datasets/derived/congestion_events.parquet` | alert service | F11 |
| Incidents layer | `GET /incidents`, WS `/ws/incidents` | provisional contract | `datasets/synthetic/v2_1/incidents.parquet` | incident service | F08 |
| Emergency requests layer | `GET /emergency/requests/{id}`, WS `/ws/emergency` | provisional contract | `datasets/supplementary/emergency_requests.parquet` | emergency service | F09 |
| Network KPIs (congestion index, trips) | not implemented (part of the `traffic` frame `kpis`) | not implemented | `datasets/synthetic/v2_1/network_state.parquet` | simulation service | F02 |

## Page 2: Intelligent Route Planner

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| Route recommendation (fastest/balanced/cooperative) | `POST /routes` | provisional contract (shape validation; coverage check deferred) | `road_edges.parquet`, `candidate_paths.parquet`, `turn_restrictions.parquet` | routing engine, coordinator, prediction service | F04, F13, F17 |
| Diverse alternatives | `POST /routes/alternatives` | provisional contract | `datasets/derived/alternative_paths.parquet`, `route_overlap` | routing engine | F05 |
| Snap/coverage errors (`OUT_OF_COVERAGE`) | inside `POST /routes` | not implemented | network bounding box and nodes | routing service | F04 |
| Route update push | WS `/ws/routes` | implemented infrastructure; events not implemented | — | routing service | F04 |

## Page 3: Predictive Traffic Intelligence

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| Forecasts at +5/+15/+30 min | `GET /predictions?horizon_min=` | provisional contract | `traffic_features.parquet` (operational columns only), `operational_features.json` | prediction service | F03, F18 |
| Alerts by level | `GET /alerts?min_level=` | provisional contract | `congestion_event_targets.parquet` (evaluation only) | alert service | F11 |
| Baseline/model error display | `GET /evaluation/results` | provisional contract | `datasets/validation/v2_1/baseline_metrics.json` | evaluation service | F03, F18 |

## Page 4: Network Impact Lab

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| Diversion what-if | `POST /impact/diversions` (traffic operator) | provisional contract | `diversion_scenarios.parquet`, `network_impact_pairs.parquet`, `road_dependencies.parquet` | simulation service with diversion controller, impact analytics | F06 |
| Long-running run progress | WS `/ws/simulation` | implemented infrastructure; events not implemented | — | background job runner | F06 |

## Page 5: Digital Twin Simulator

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| Scenario catalog | `GET /scenarios` | provisional contract | `datasets/scenarios/scenario_catalog.json`, `adoption_profiles.json` | scenario loader | F14 |
| Start/pause/reset/step | `POST /simulation/{start,pause,reset,step}` (admin) | provisional contract | `od_demand.parquet`, `incident_library.parquet` | simulation service (two matched instances) | F02, F10, F12, F21 |
| Simulation state | `GET /simulation/status` | provisional contract | — | simulation service | F21 |
| Side-by-side frames | WS `/ws/simulation` | implemented infrastructure; events not implemented | — | simulation service | F12 |
| Coordinated distribution strategy | `POST /optimization/plans` (traffic operator) | provisional contract | `alternative_paths`, `road_criticality` | coordinator | F07, F13 |

## Page 6: Emergency Response

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| Submit/compare E1–E3 | `POST /emergency/requests` (emergency operator) | provisional contract | `emergency_requests.parquet`, `hospitals.parquet`, `hospital_access_mapping.parquet`, `emergency_vehicle_profiles.json`, `signal_approaches.parquet` | emergency routing service, simulation with probe and simulated pre-emption | F09, F19 |
| Request result | `GET /emergency/requests/{id}` | provisional contract | same | emergency service | F09 |
| Push updates | WS `/ws/emergency` | implemented infrastructure; events not implemented | — | emergency service | F09 |

## Page 7: Incident Management

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| List incidents (paginated) | `GET /incidents` | provisional contract (pagination convention implemented) | incident store (SQLite, Phase 2B migration) | incident service | F08 |
| Create incident / closure | `POST /incidents` (traffic operator) | provisional contract; auth implemented | `incident_library.parquet` (templates), `road_criticality.parquet` | incident service, simulation engine, router | F08 |
| Clear incident | `DELETE /incidents/{id}` (traffic operator) | provisional contract; auth implemented | — | incident service | F08 |
| Closure push | WS `/ws/closures`, `/ws/incidents` | implemented infrastructure; events not implemented | — | incident service | F08 |
| Admin action audit | `GET /system/audit-log` (admin) | implemented infrastructure | none | incident service writes audit rows | — |

## Page 8: Analytics and Research

| Capability | Proposed endpoint | Status | Dataset dependency (provisional) | Phase 2B dependency | Features |
|---|---|---|---|---|---|
| Dataset version, counts, checksums | not implemented (planned `GET /datasets`) | not implemented | `dataset_registry.json`, `complete_dataset_manifest.json` | dataset loader | F20 |
| Run metrics | `GET /analytics?run_id=` | provisional contract | stored runs | analytics service | F20, F23 |
| Demand heatmaps | `GET /demand` | provisional contract | `od_demand.parquet`, `demand_zones.parquet` | dataset loader | F15 |
| Experiments | `POST /experiments`, `GET /experiments/{id}` (admin) | provisional contract | scenarios, result store | experiment runner | F12, F20 |
| Evaluation results with CI | `GET /evaluation/results` | provisional contract | `experiments/results/*` | evaluation service | F20 |
| CSV export | not implemented (`Accept: text/csv`) | not implemented | — | analytics service | F20 |

## Features without a page-level endpoint

| Feature | Note |
|---|---|
| F10 peak-hour scenarios | parameters of `POST /simulation/start` |
| F22 mixed vehicle simulation | engine extension (Phase 3+); no endpoint |
| F23 environmental impact | optional analytics metric |
| F24 public transport | research only; no endpoint |

## Official challenge coverage (extension points)

| Challenge | Domain(s) in the service registry |
|---|---|
| C1 traffic prediction | `congestion_predictions`, `alerts` |
| C2 dynamic routing | `routes`, `alternative_routes`, `emergency_requests` |
| C3 network-level optimization | `network_optimization`, `network_impact`, `scenarios_simulation` |
| C4 demand analysis | `demand_analysis` |
| C5 road restrictions | `incidents`, `road_network` |
| C6 multi-objective optimization | `routes`, `network_optimization` (`OptimizationRequest` weights) |
| C7 data quality | `traffic_conditions` (`quality`, `estimate_source`, freshness fields) |
| C8 scalability | infrastructure (rate limit, timeouts, metrics); `analytics`, `evaluation_results` |
