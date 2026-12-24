# Technical Architecture

## 1. Principles

* **Modular monolith** (one FastAPI process plus one React SPA) for the hackathon. No microservices.
* **Offline-first demo**: every dataset is local, with no external API at runtime.
* **Deterministic replay**: a seed plus a scenario file fully define a run.
* **Separation of optimiser and evaluator**: routing strategies never read simulator internals.

## 2. Overall system

```mermaid
flowchart LR
  subgraph Data["Data layer (Phase 1 - implemented)"]
    OSM[(OSM GraphML<br/>road_edges.parquet)]
    SYN[(historical_traffic.parquet<br/>features / targets)]
    SCN[(scenario YAML)]
  end
  subgraph Backend["FastAPI modular monolith (Phase 2-7)"]
    API[REST + WebSocket API]
    RT[Routing engine<br/>Dijkstra / A* / diverse K-paths]
    CO[Coordinator<br/>marginal-cost + fairness]
    PR[Prediction service<br/>XGBoost + baselines]
    SIM[Simulation engine<br/>queue model, steppable]
    ST[(Traffic state store<br/>in-memory + SQLite)]
    AN[Analytics / experiments]
  end
  subgraph Frontend["React + MapLibre (Phase 6)"]
    CC[Command center]
    RP[Route planner]
    FC[Forecast]
    DT[Digital twin<br/>side-by-side]
    AR[Analytics]
    IM[Incidents]
  end
  OSM --> RT & SIM
  SYN --> PR
  SCN --> SIM
  SIM -- observations --> ST
  ST --> PR --> CO
  RT --> CO --> API
  SIM --> AN --> API
  API <--> Frontend
```

## 3. Data collection pipeline (implemented)

```mermaid
flowchart TD
  A[Overpass API via OSMnx<br/>cached, retries] --> B[dhaka_network.graphml]
  A2[OSM POIs] --> P[dhaka_landuse_pois.geojson]
  Z[Zenodo DhaTraX aggregates] --> D[combined_traffic_5min.csv]
  B --> C[build_road_network.py<br/>clean, parse, estimate lanes/speed/capacity]
  C --> E[road_edges / nodes / capacity<br/>sim subnetwork 517 edges]
  E & P --> F[demand zones + OD model]
  D --> K[calibrate_demand.py] --> F
  F --> G[queue_model.py loading<br/>30 days x 5 min]
  G --> H[historical_traffic.parquet<br/>+ observation layer]
  H --> I[build_features.py<br/>lags, neighbours, targets, split]
  E --> S[generate_scenarios.py<br/>12 scenarios + smoke runs]
  H & I & S --> V[validate_datasets.py<br/>49 checks] --> M[dataset_manifest.json<br/>SHA-256]
```

## 4. Simulation flow (Phase 3, based on the Phase 1 engine)

```mermaid
sequenceDiagram
  participant UI
  participant API
  participant SIM as Simulation engine
  participant STR as Strategy (baseline / TransitIQ)
  UI->>API: POST /api/simulation/start {scenario, seed, strategy, adoption}
  loop every step (5 min sim time, 10 substeps)
    SIM->>SIM: generate OD demand (Poisson, seeded)
    SIM->>STR: observations (possibly delayed / missing)
    STR-->>SIM: path choice per new trip (compliant share)
    SIM->>SIM: load network: discharge, spillback, incidents
    SIM-->>API: edge states + KPIs
    API-->>UI: WS /ws/traffic frame
  end
  UI->>API: pause / step / reset (deterministic replay)
```

## 5. Prediction pipeline (Phase 4)

```mermaid
flowchart LR
  O[Latest observations<br/>per edge] --> Q{Quality gate}
  Q -- ok --> F[Feature builder<br/>same code as build_features.py]
  Q -- missing / stale --> I[Fallback: same-slot history,<br/>neighbour mean, persistence] --> F
  F --> M1[XGBoost h = 5/15/30 min]
  F --> M0[Baselines]
  M1 --> U[Prediction + reliability flag<br/>quantile / residual-based band]
  M0 --> U
  U --> C[Coordinator and Forecast page]
```

## 6. Route recommendation flow

```mermaid
flowchart TD
  R[POST /api/routes<br/>origin, destination, mode] --> V{Validate coordinates<br/>snap to network <= 400 m}
  V -- invalid --> E1[422 error]
  V --> K[Diverse K-shortest candidates]
  K --> X[Remove closed / restricted paths]
  X -- none --> E2[200 with no_route reason]
  X --> T[Time-dependent ETA with predictions]
  T --> MC[Marginal network cost with anticipated load U]
  MC --> FA{Fairness: ETA <= (1+ε) ETA_fastest}
  FA -- none feasible --> FB[Return fastest, fairness_fallback = true]
  FA --> S[Multi-objective score, choose route]
  S --> U2[Commit to anticipated load U]
  U2 --> RESP[Routes + explanation + detour]
```

## 7. Incident handling

```mermaid
flowchart LR
  A[Admin: POST /api/incidents<br/>road_id, type, capacity x, duration] --> B[Validate road_id, auth token]
  B --> C[State store: effective capacity / closure]
  C --> D[Simulator applies at next substep]
  C --> E[Router: closed edges excluded immediately]
  C --> F[Predictor: incident_active feature]
  E --> G[Active trips through the edge: reroute (stability exception)]
  H[DELETE /api/incidents/id] --> C
```

## 8. Performance comparison (Phase 7-8)

```mermaid
flowchart LR
  S[Scenario + seed] --> A1[Run A: shortest distance]
  S --> A2[Run B: current fastest]
  S --> A3[Run C: predicted fastest]
  S --> A4[Run D: TransitIQ coordinated]
  S --> A5[Run E: coordinated, no prediction]
  A1 & A2 & A3 & A4 & A5 --> L[Same independent queue loader<br/>identical demand draws]
  L --> M[Metrics: TSTT, P95, queues, detour, fairness]
  M --> R[experiments/results + Analytics page]
```

## 9. Simulation engine choice

| Criterion | Option A: SUMO + TraCI | Option B: custom Python queue model |
|---|---|---|
| Development time | High (network conversion, demand files, TraCI control loop) | **Low** (Phase 1 engine exists and is tested) |
| Realism | **Microscopic**, lane-level | Mesoscopic queues; no lanes or signals |
| Installation complexity | External binary, version coupling | **pip only** |
| Reliability for a live demo | Medium (process control, GUI) | **High** (in-process, deterministic) |
| Integration with FastAPI / WebSocket | Via TraCI socket | **Native** |
| Reproducibility | Good with seeds | **Exact** (verified: same seed, identical day) |
| Mixed Dhaka traffic | Needs vehicle-type calibration | Aggregate (simplified) |
| Hardware | Heavier | 30 days simulated in 4.8 min on this laptop |

**Decision:** primary = **Option B** (custom queue model, refactored into `simulation/engine` with step/pause/reset). Fallback = SUMO for an offline validation run, if time permits after the MVP. Team experience assumption: Python and data skills are stronger than SUMO expertise. Revisit this if the team has SUMO experience.

## 10. Technology stack

| Layer | Choice | Version status |
|---|---|---|
| Data / GIS | OSMnx, GeoPandas, NetworkX, Shapely, PyProj, Pandas, NumPy, PyArrow, SciPy | **Installed and tested** (see requirements.txt) |
| ML | scikit-learn, XGBoost | Installed; XGBoost import-tested; training in Phase 4 |
| Backend | Python 3.12, FastAPI, Pydantic v2, Uvicorn, WebSocket | Planned; check versions in Phase 2 |
| Frontend | React + TypeScript + Vite, Tailwind CSS, MapLibre GL JS, Recharts | Planned; check versions in Phase 6 |
| Storage | Parquet (history), GeoJSON (map), GraphML (network), SQLite (runs, incidents, experiments) | Parquet/GeoJSON/GraphML in use |
| Testing | pytest (41 tests passing after Phase 1.5), Locust (API load), Vitest / Playwright (frontend) | pytest in use |
| Deployment | Local `uvicorn` + `vite preview`; Docker Compose optional | Planned |

## 11. Storage architecture

* Read-only static assets loaded at startup: `road_edges.parquet`, `sim_edges.geojson`, `candidate_paths.parquet`, the model file.
* Runtime state in memory: numpy arrays indexed by `sim_edge_index` (517 edges), so a full network frame is about 10 KB.
* SQLite: incidents, simulation runs (seed, scenario, strategy), experiment results, API audit log for admin actions.
* No personal data stored. Vehicle ids are simulation-generated and anonymous.

## 12. Scalability and migration path

| Concern | Hackathon | Production path |
|---|---|---|
| Network size | 517-edge subnetwork, 15k-edge display network | Contraction hierarchies / CH-based routing (e.g. a dedicated routing engine), PostGIS for geometry |
| Concurrent requests | Batch requests in 30 s windows; per-batch coordinator lock; precomputed candidate paths per zone pair | Redis for anticipated-load counters, sharded coordinators by region, task workers (e.g. Celery / RQ) |
| Traffic feeds | Synthetic | Streaming ingestion (probe vehicles, cameras such as DhaTraX-style pipelines), data-quality service |
| Storage | Parquet + SQLite | PostgreSQL + PostGIS, time-series store |
| Models | Single XGBoost per horizon | Scheduled retraining, drift monitoring, per-region models |

## 13. Phase 1.6 final architecture (planned; revised with dataset findings)

Nothing in this section is implemented. It records the planned stack and the decisions that the Phase 1.6 dataset results changed.

### 13.1 Planned stack

| Layer | Components |
|---|---|
| Frontend | React, TypeScript, Vite, Tailwind CSS, shadcn/ui, MapLibre GL JS, Recharts, optional Deck.gl. Pages: [frontend_product_plan.md](frontend_product_plan.md) |
| Backend | Python 3.12, FastAPI, Pydantic v2, WebSocket (`/ws/traffic`, `/ws/simulation`) |
| Data | Parquet (history, features, derived network), GeoJSON (map layers), GraphML (OSM graph), SQLite (runs, incidents, experiment results), `datasets/dataset_registry.json` as the single entry point |
| GIS | OSMnx, NetworkX, GeoPandas, Shapely, PyProj |
| Machine learning | scikit-learn, XGBoost, optional quantile prediction |
| Simulation | The existing corrected engine (`scripts/generation/queue_model_v2.py`): aggregate spatial-queue flow, 10 s substeps, fixed-time signals with time-of-day plans, emergency probe compatibility, reproducible scenario replay |
| Testing | pytest now; API load testing and frontend testing later |

```mermaid
flowchart LR
  subgraph Data["Data layer (Phase 1-1.6, implemented)"]
    REG[(dataset_registry.json)]
    V21[(synthetic/v2_1<br/>traffic, features, signals)]
    SUP[(supplementary<br/>hospitals, facilities, restrictions,<br/>signals, weather)]
    DER[(derived<br/>adjacency, dependencies, criticality,<br/>alternatives, OD, bottlenecks, events)]
    SCN[(scenarios<br/>catalog S01-S20, incidents,<br/>diversions, emergency pairs)]
  end
  subgraph Backend["FastAPI modular monolith (planned)"]
    LOAD[Dataset loader<br/>reads the registry]
    GRAPH[Graph service<br/>restriction-aware]
    SIM[Simulation service<br/>engine v2.1, step/replay]
    PRED[Prediction service<br/>operational features only]
    ROUTE[Routing + coordinator<br/>strategies A-F, E1-E3]
    ALERT[Alert service<br/>hysteresis levels]
    IMPACT[Network impact analytics]
    EXP[(SQLite: runs, incidents,<br/>results)]
  end
  subgraph Frontend["React + MapLibre (planned)"]
    P[8 pages]
  end
  REG --> LOAD
  V21 & SUP & DER & SCN --> LOAD
  LOAD --> GRAPH & SIM & PRED & ALERT & IMPACT
  SIM -- observations --> PRED --> ROUTE
  GRAPH --> ROUTE
  PRED --> ALERT
  SIM --> IMPACT --> EXP
  ROUTE & ALERT & IMPACT & SIM --> API[REST + WebSocket] <--> P
```

### 13.2 Decisions revised by the Phase 1.6 findings

| Finding | Architecture consequence |
|---|---|
| The simulated network has 517 edges and loads in memory as numpy arrays; one V2.1 day runs in about 110 s on this laptop (30 days in about 55 min) | The simulator runs in-process, faster than real time. A live 5-minute frame is cheap; a full-day what-if run must be a background job with progress, not a blocking request |
| Most edges stay near free flow; congestion is concentrated on the signal-controlled approaches and a few bottlenecks (`datasets/derived/bottlenecks.parquet`) | The prediction service and alerts are evaluated on the congested subset, not only overall. The Command Center highlights bottlenecks, not average speed |
| Junction connectors under 25 m are a modelling device | The graph service keeps them for routing continuity but hides them on the map and excludes them from road-level metrics and ML targets |
| 30 of the simulated junction clusters are signal-controlled, and only 12 of them match an OSM signal tag within 30 m | Signals are configuration, not ground truth. The signal plan comes from `signal_parameters.parquet` and `signal_plans.json` and is shown as "assumed" in the UI |
| OSM gives 499 edge-level rules (one-way, access; 419 on simulated edges) but only 25 turn-restriction relations, of which 1 maps to the simulated network and 16 cannot be resolved | Turn restrictions are a thin layer: the routing graph applies `turn_restrictions.parquet` on the full network, the simulator uses only the mapped subset, and API responses say which graph was used |
| 90 of 250 hospitals are reachable on the network within the snap limits | The emergency module routes only to the mapped hospitals and reports "not network accessible" for the others, rather than snapping far away |
| Some features in `traffic_features.parquet` are simulator-only (true queue, true demand) | Two manifests: `datasets/manifests/operational_features.json` (allowed as prediction input) and `simulator_features.json` (experimental upper bound only). The prediction service loads only the operational list |
| DhaTraX covers 3 sites over a few hours per day in April 2026 | Calibration reference only, never a runtime input. The Analytics page shows it as a separate, labelled series |
| Simulated flow on the comparable approaches is about 15 % of their capacity and of the DhaTraX flow; their low speed comes from fixed-time red time, not from volume ([traffic_flow_audit.md](audits/traffic_flow_audit.md)) | No absolute flow claims in the UI; flows are shown relative to capacity, and delay is split into signal and queue delay |

### 13.3 Future module boundaries

| Module | Input contract | Output contract |
|---|---|---|
| `data.loader` | `dataset_registry.json` | typed tables keyed by `road_id` and `sim_edge_index` |
| `graph` | `road_edges`, `road_nodes`, `turn_restrictions`, `intersection_movements` | NetworkX DiGraph, restriction-aware |
| `simulation` | scenario entry from `scenario_catalog.json`, seed | per-interval edge state with the `historical_traffic` columns |
| `prediction` | operational features at time t | speed, level and probability per horizon, with the model id |
| `routing` | OD request, strategy id, state | ranked routes with ETA, detour and explanation |
| `alerts` | predictions + observed level | alert events with level, lead time and confidence |
| `impact` | diversion request (road, percentage, window) | per-edge deltas, ΔTSTT, secondary congestion, recovery |
| `emergency` | emergency request, strategy E1/E2/E3 | response metrics in the `result_schemas.json` format |

Details: [phase_2_handoff.md](phase_2_handoff.md).
