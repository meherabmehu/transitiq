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
