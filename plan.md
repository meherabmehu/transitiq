# TransitIQ - Master Project Plan

**Predictive Urban Mobility Intelligence and Dynamic Traffic Optimization System**
*Predict Congestion. Optimize Mobility. Transform Cities.*

YSSE Innovation 1.0, Inter-Wing Hackathon 2026, Problem 05 (Smart Mobility). Study area: Dhaka, Bangladesh. Plan version: end of Phase 1.5 (dataset audit and V2 dataset), 24 December 2026 (Asia/Dhaka).

> **Status in one line.** Phase 1 (research, data foundation, validation, documentation) and Phase 1.5 (dataset audit, gridlock diagnosis, calibrated V2 dataset) are complete. See §63 for the Phase 1.5 findings, which revise parts of §20, §24 and §55. The application itself (API, routing coordinator, ML model, frontend, experiments) is **not implemented yet**. Every traffic value in this repository is **synthetic**. Road geometry is real OpenStreetMap data.

Supporting documents: [research](docs/research.md) · [architecture](docs/architecture.md) · [algorithms](docs/algorithms.md) · [evaluation](docs/evaluation.md) · [API](docs/api_specification.md) · [traceability](docs/requirements_traceability.md) · [dataset sources](docs/dataset_sources.md) · [data dictionary](docs/data_dictionary.md) · [assumptions](docs/assumptions.md) · [compliance](docs/competition_compliance.md) · [roadmap](docs/development_roadmap.md) · [quality report](datasets/validation/quality_report.md)

---

## 1. Project overview

TransitIQ predicts short-term congestion on Dhaka's arterial network and recommends routes **for the network as a whole**, not just for one driver. Each recommendation accounts for the extra delay it imposes on other travellers (marginal cost) and for the recommendations already given (anticipated load). A hard fairness cap limits how much any individual is asked to give up. A digital-twin simulation compares this coordinated strategy against conventional routing under identical demand, incidents and seeds.

**Primary research question:** *Can coordinated predictive route recommendations reduce total network travel time while limiting additional travel time for individual travellers?*

## 2. Competition requirements

| Group | Requirements |
|---|---|
| Critical challenges C1-C8 | Traffic prediction, dynamic routing, network-level optimisation, demand analysis, road restrictions, multi-objective optimisation, data quality, scalability |
| Expected application | Road network representation, traffic information management, congestion prediction, dynamic route optimisation, alternative route comparison, geospatial visualisation, transportation analytics, performance evaluation under multiple scenarios |
| Judging focus F1-F10 | Problem understanding, research, architecture, working implementation, intelligent component, data validation, testing, evaluation, security/reliability, future scalability |
| Research questions Q1-Q5 | See §5 |
| Constraints | 36-hour hackathon; free/open tools; honest disclosure of data and AI assistance |

The full mapping is in §14 and [docs/requirements_traceability.md](docs/requirements_traceability.md).

## 3. Problem background

Dhaka is among the most congested large cities. Openly licensed measurements are rare: the DhaTraX dataset (three Dhaka sites, April 2026) shows a daytime median speed of **11.4 km/h** (IQR 8.6-16.5) on 5-minute aggregates ([research §4](docs/research.md)). Traffic is mixed (cars and microbuses 28-36 %, motorcycles 27-34 %, CNG auto-rickshaws 15-27 %), the arterial network is sparse and attribute data are incomplete (93.9 % of edges in our area lack `maxspeed`, 86.6 % lack `lanes`). Navigation apps optimise each trip separately. When many drivers get the same "best" alternative, the congestion moves instead of disappearing.

## 4. Root cause analysis

```mermaid
flowchart LR
  A[Demand > arterial capacity at peaks] --> C[Recurrent congestion]
  B[Incidents, rain, events] --> D[Non-recurrent congestion]
  E[Uncoordinated selfish routing] --> F[Load shifts to the same alternatives]
  G[Reactive information: current, not predicted state] --> F
  H[Missing / delayed / unreliable data] --> G
  F --> I[Higher total system travel time]
  C --> I
  D --> I
```

TransitIQ cannot add road capacity. It addresses the controllable causes: **E** (coordination), **G** (prediction) and **H** (data-quality handling), and it measures how much they matter under **A-B**.

## 5. Research questions

| ID | Question | How answered |
|---|---|---|
| Q1 | Can shortest-route recommendations make the network worse? | Strategies A/B (shortest, current-fastest) vs D (coordinated) on S02/S04/S05; Braess/UE-SO theory |
| Q2 | How does the system adapt to unusual patterns? | Incident and rain scenarios (S04-S07), incident features, reliability flags, fallback chain |
| Q3 | What if many users get the same alternative? | Anticipated-load coordination (§30) vs predicted-fastest (C), adoption sweep (S11) |
| Q4 | How to balance multiple objectives? | Hard constraints + weighted score, Pareto plot of TSTT vs P95 detour (§29) |
| Q5 | How do prediction errors affect route quality? | Error-injection sweep (S10), break-even error level |
| Primary | Coordinated predictive routing vs individual detour | Paired experiments, strategies A-E ([evaluation](docs/evaluation.md)) |

## 6. Research findings

From 26 verified sources ([docs/research.md](docs/research.md), DOIs checked against Crossref/DataCite):

1. **UE vs SO.** Selfish routing reaches user equilibrium. The system optimum is reached by routing on **marginal cost** MC = T + v·T' (Wardrop 1952; Sheffi 1985). The price of anarchy is bounded (4/3 for linear latencies, Roughgarden & Tardos 2002), so expectations of large gains need scrutiny.
2. **Fairness.** Pure SO can disadvantage some drivers. Constrained SO keeps routes close to user-acceptable ones (Jahn et al. 2005; Eikenbroek et al. 2022). This is the basis of the fairness cap.
3. **Dynamics.** Static BPR has no queues or spillback. Queue-based dynamic network loading (Daganzo 1994; Peeta & Ziliaskopoulos 2001) is needed for credible evaluation.
4. **Forecasting.** Historical-average and persistence baselines are strong (Vlahogianni et al. 2014). Gradient-boosted trees (XGBoost) handle missing values natively.
5. **Dhaka data.** No open segment-level speed histories or OD matrices exist for the area. DhaTraX is the only open, machine-readable measurement source found, so we use real geometry plus synthetic traffic.

## 7. Existing approaches and limitations

| Approach | Limitation that TransitIQ addresses |
|---|---|
| Consumer navigation (individual fastest route) | No network objective; herding onto shared alternatives |
| Static traffic assignment (Frank-Wolfe UE/SO) | Planning tool; no time dynamics, queues or real-time requests |
| Microscopic simulation (SUMO) | Realistic but heavy to install and calibrate in 36 h; we keep it as an optional cross-check |
| Deep spatio-temporal forecasting (GNNs) | Data-hungry; cannot be validated on synthetic data in 36 h |
| Signal control / RL | Out of scope (no signal data for Dhaka) |

Details: [research §3](docs/research.md).

## 8. Proposed innovation

1. **Coordinated predictive routing.** Marginal-cost incremental assignment that uses *predicted* background flow plus *anticipated* TransitIQ assignments, so successive requests see an alternative's rising cost ([algorithms §6](docs/algorithms.md)).
2. **Hard individual fairness cap**: ETA ≤ (1 + ε) x the fastest feasible ETA, with per-session detour credit.
3. **Independent evaluation loader.** Results are measured in the dynamic queue simulator, not in the optimiser's own BPR model, which avoids self-confirming results.
4. **Honest Dhaka grounding.** Real OSM network, estimated attributes with provenance, and demand level calibrated against real DhaTraX speeds, with the remaining gap disclosed.

## 9. Project objectives

| # | Objective | Measure |
|---|---|---|
| O1 | Reproducible Dhaka data foundation | 49/49 validation checks; one-command rebuild (**achieved**) |
| O2 | Short-term forecasts at 5/15/30 min | Test MAE vs persistence and historical average |
| O3 | Coordinated routing that lowers total system travel time (TSTT) | ΔTSTT vs strategies B/C (target 10-20 %; **target, not result**) |
| O4 | Bounded individual detour | Realised detour P95 ≤ 15 % |
| O5 | Interactive, reliable demo | End-to-end flow without failure; offline mode |
| O6 | Measured evidence | Paired results over 3 seeds with uncertainty |

## 10. Scope

Study area: 3 km radius around 23.7772 N, 90.3800 E (Farmgate, Agargaon, Bijoy Sarani, Shyamoli, Mohakhali). The full network is used for display and context. Simulation and routing run on the 517-edge trunk/primary/secondary subnetwork. Time resolution is 5 minutes, with a 30 s simulation substep. Users: traffic operators and travellers (simulated).

## 11. Out-of-scope features

Real-time feeds from real sensors, signal control, public transport and non-motorised modes, lane-level and turn-movement modelling, turn restrictions, city-wide coverage, mobile apps, cloud deployment, payments, real personal location data.

## 12. Functional requirements

| ID | Requirement | Prio |
|---|---|---|
| FR1 | Load and display the road network with congestion colours | P0 |
| FR2 | Serve current edge states with freshness flags | P0 |
| FR3 | Forecast speed and congestion level at 5/15/30 min per edge | P0 |
| FR4 | Recommend up to 5 diverse routes with ETA, detour and explanation | P0 |
| FR5 | Coordinate recommendations network-wide with a fairness cap | P0 |
| FR6 | Create, modify and remove incidents and closures; routes avoid closed edges | P0 |
| FR7 | Run, pause, step and reset the simulation deterministically | P0 |
| FR8 | Side-by-side baseline vs TransitIQ simulation | P0 |
| FR9 | Analytics: TSTT, travel times, queues, throughput, detours; CSV export | P0 |
| FR10 | Handle missing/delayed data with a fallback chain | P0 |
| FR11 | Run batch experiments over scenarios x strategies x seeds | P1 |
| FR12 | Route preference modes: fastest, balanced, cooperative | P1 |
| FR13 | What-if analysis page | P2 |

## 13. Non-functional requirements

| ID | Requirement | Target |
|---|---|---|
| NFR1 | Route API latency | P95 < 500 ms under a documented Locust workload |
| NFR2 | Simulation speed | 1 simulated hour < 30 s wall time (517 edges) |
| NFR3 | Reproducibility | Same seed gives identical outputs (verified for the generator) |
| NFR4 | Offline demo | Runs without internet from local files |
| NFR5 | Security | Admin token for mutating endpoints, input validation, rate limits |
| NFR6 | Privacy | No real personal data; anonymous simulated vehicle ids |
| NFR7 | Maintainability | Modular monolith, typed Python, tests in CI-ready pytest |
| NFR8 | Accessibility | Colour-blind-safe congestion palette, readable typography |

## 14. Requirements traceability

Full matrix (feature, approach, dataset, module, test, metric, demo, priority, status): [docs/requirements_traceability.md](docs/requirements_traceability.md). Summary:

| Requirement | Feature (§) | Status |
|---|---|---|
| C1 Prediction | §32-34 | Data and features ready |
| C2 Dynamic routing | §28, §36 | Designed; K-path prototype implemented |
| C3 Network-level optimisation | §30 | Designed |
| C4 Demand analysis | §25 | Synthetic OD data ready |
| C5 Road restrictions | §35 | Generator implemented and validated (no turn restrictions) |
| C6 Multi-objective | §29 | Designed |
| C7 Data quality | §23, §33 | Observation layer and missingness features implemented |
| C8 Scalability | §46 | Designed |

## 15. Target users

| User | Need | Page |
|---|---|---|
| Traffic operations officer (DMP / DTCA-type) | See network state, foresee congestion, respond to incidents | Command Center, Incidents, Forecast |
| Transport planner / researcher | Compare strategies, inspect fairness | Digital Twin, Analytics |
| Traveller (simulated) | A good route with an honest ETA and a bounded detour | Route Planner |
| Judge / evaluator | Verify claims quickly | Analytics, reports |

## 16. User journeys

1. **Operator, accident response.** Command Center shows a spike on Bijoy Sarani -> adds a "major accident, 30 % capacity, 60 min" -> forecast for the next 30 min turns red upstream -> the system spreads new requests over 3 alternatives -> Analytics shows queue and TSTT against the uncoordinated run.
2. **Traveller.** Picks Shyamoli -> Mohakhali at 08:30 -> sees 3 routes. The recommended one is +6 % for them and reduces added network delay. Switching to "fastest" mode is always possible.
3. **Researcher.** Selects S05 closure, strategies B and D, seeds 42-44 -> runs the experiment -> exports CSV of TSTT, P95 travel time and detour distribution.

## 17. Technical architecture

Modular monolith: a FastAPI backend holds network, state, prediction, routing and simulation services in one process. A React frontend talks to it over REST and WebSocket.

```mermaid
flowchart LR
  subgraph Data[Phase 1 data - implemented]
    OSM[(OSM network)] --> PROC[processed road graph]
    DX[(DhaTraX)] --> CAL[demand calibration]
    PROC --> GEN[synthetic traffic generator]
    CAL --> GEN
    GEN --> FEAT[features + split]
  end
  subgraph Backend[FastAPI - planned]
    NET[network service] --> ROUTE[routing + coordinator]
    STATE[traffic state store] --> PRED[prediction service]
    PRED --> ROUTE
    SIM[simulation engine] --> STATE
    ROUTE --> SIM
    ANA[analytics + experiments]
  end
  FEAT --> PRED
  PROC --> NET
  Backend <-->|REST + WS| UI[React + MapLibre]
```

Seven detailed diagrams (system, data pipeline, simulation, prediction, routing, incidents, comparison) are in [docs/architecture.md](docs/architecture.md).

## 18. Technology stack

| Layer | Choice (pinned where installed) |
|---|---|
| Data / GIS | Python 3.12.10, OSMnx 2.2.0, NetworkX 3.7, GeoPandas 1.2.1, Shapely 2.2.0, pyproj 3.8.0, pandas 3.1.2, NumPy 2.5.5, SciPy 1.18.1, PyArrow 27.0.0 |
| ML | scikit-learn 1.10.0, XGBoost 3.5.0 |
| Simulation | Custom vectorised queue model (implemented); SUMO optional |
| Backend (planned) | FastAPI, Pydantic, Uvicorn, WebSocket |
| Frontend (planned) | React, TypeScript, Vite, Tailwind CSS, MapLibre GL JS, Recharts |
| Storage | Parquet, GeoJSON, GraphML, SQLite (planned for runs and experiments) |
| Testing | pytest 9.2.0; Locust and frontend tests planned |
| Deployment | Local reproducible run; Docker where practical |

## 19. Dataset strategy

Real where possible, synthetic where necessary, labelled everywhere:

* **Real geography**: OSM road network and POIs (ODbL).
* **Real calibration reference**: DhaTraX 5-min speeds (CC BY 4.0), used only to choose the demand level.
* **Synthetic traffic**: 30 days x 5 min x 517 edges from a calibrated queue model, with an observation layer (noise, missing data, outages).
* Rejected: scraping commercial map traffic (not permitted), image datasets (no travel-time histories), unverified news statistics.

## 20. Collected datasets and actual statistics

| Dataset | Rows x cols | Size | Classification | In Git |
|---|---|---|---|---|
| `raw/osm/dhaka_network.graphml` | 6,267 nodes / 14,981 edges | 6.8 MB | Real (OSM) | Yes |
| `raw/osm/dhaka_landuse_pois.geojson` | 1,346 POIs | 0.4 MB | Real (OSM) | Yes |
| `raw/external/dhatrax/Traffic_Analysis.zip` (5-min table 458 x 71) | - | 6.8 MB | Real observations (third party) | Yes |
| `processed/road_edges.parquet` | 14,981 x 42 | 1.4 MB | Real + estimated attributes | Yes |
| `processed/road_nodes.parquet` | 6,267 x 8 | 0.3 MB | Real | Yes |
| `processed/road_capacity.parquet` | 14,981 x 21 | 0.4 MB | Estimated | Yes |
| `synthetic/historical_traffic.parquet` | 4,466,880 x 37 | 92.1 MB | Synthetic | No (rebuilt) |
| `synthetic/od_demand.parquet` | 1,953,369 x 5 | 4.4 MB | Synthetic | Yes |
| `synthetic/incidents.parquet` | 88 x 12 | <0.1 MB | Synthetic | Yes |
| `synthetic/network_state.parquet` | 8,640 x 12 | 0.4 MB | Synthetic | Yes |
| `synthetic/weather.parquet` | 8,640 x 2 | 0.1 MB | Synthetic | Yes |
| `synthetic/demand_zones.parquet` | 26 x 18 | <0.1 MB | Synthetic from real POI counts | Yes |
| `synthetic/candidate_paths.parquet` | 1,680 x 7 | 0.2 MB | Derived | Yes |
| `synthetic/traffic_features.parquet` | 4,466,880 x 31 | 145.2 MB | Derived | No (rebuilt) |
| `synthetic/traffic_targets.parquet` | 4,466,880 x 7 | 45.2 MB | Derived | No (rebuilt) |

*Phase 1.5 note:* these are the V1 figures. The V2 dataset and the audit that revised them are in §63.

Measured generator outcomes (seed 42, 1-30 Sep 2026 synthetic calendar): 3,633,673 trips generated; 0.083 % diverted by gridlock release; 1,510 unserved at the end; 88 incidents; 6 demand events; 9 rain days; observation missing rate 1.56 %. Congestion level shares: level 0 97.8 %, level 3 1.85 %. Weekday 08-11 median speed 33.7 km/h. Checksums: [dataset_manifest.json](datasets/validation/dataset_manifest.json).

## 21. Dataset licensing

OSM data © OpenStreetMap contributors, ODbL 1.0 (derived database, attribution required, share-alike). DhaTraX: CC BY 4.0, attribution to A. Protim Roy and A. Enam (2026), DOI 10.5281/zenodo.22157752. Synthetic outputs are project outputs. Details: [docs/dataset_sources.md](docs/dataset_sources.md).

## 22. Data preprocessing

`scripts/preprocessing/build_road_network.py`: parse OSM tags -> normalise highway class -> lanes per direction = ceil(total/2) when two-way -> free-flow speed = min(class default, maxspeed) -> capacity = lanes x per-lane class capacity -> free-flow time, storage capacity -> `routable = False` for restricted access -> stable `road_id = "{u}_{v}_{key}"` -> simulation subnetwork = largest strongly connected component of trunk/primary/secondary(+links) inside the bbox. Metric work uses UTM 46N (EPSG:32646) and storage uses WGS84. Every estimated value has a `*_method` / `*_imputed` provenance column ([assumptions](docs/assumptions.md)).

## 23. Data quality validation

`scripts/validation/validate_datasets.py` runs **49 checks: 49 passed, 0 failed** ([quality_report.md](datasets/validation/quality_report.md)). Groups: network (connectivity, landmarks, geometry, diverse corridors), traffic (schema, completeness, ranges, conservation, closures, determinism), features (lag/target alignment, no leakage), split (chronological, gap) and scenarios. Corrections found by validation: the Mohakhali landmark was 739 m off the network and was moved to the OSM feature centre (now 198 m); a tuple-lambda bug in the validator was fixed; line endings were normalised for stable checksums.

## 24. Synthetic data methodology

Seeded (default 42), vectorised and deterministic. Calendar: 30 days from 2026-09-01, 5-min intervals, Asia/Dhaka, weekend Friday-Saturday. Pipeline: zones -> OD demand by hourly profile, day type, events and rain -> diverse K paths -> logit + habitual route choice on lagged travel times -> spatial-queue loading (30 s substeps) -> observation layer (noise, 1.5 % random missing, 1 % outages). The demand level (130,000 base daily trips) is the highest *feasible* level when calibrated against DhaTraX daytime speeds. Full method: [algorithms §11](docs/algorithms.md), [assumptions](docs/assumptions.md).

## 25. Traffic demand modelling

* **Zones**: 18 internal zones (k-means on network nodes, weighted by OSM POI counts with sqrt dampening) and 8 gateways at the bbox edge. Up to 3 loading nodes per zone, at least 150 m apart.
* **OD**: gravity-like weights; 35 % gateway share; 15 % background.
* **Time profile**: bimodal weekday profile (morning and evening peaks), weekend factor 0.75, 6 demand events (zone-specific surges), rain multipliers.
* Analysis features for C4: hourly and zone aggregates in `od_demand` and `demand_zones`.

## 26. Graph representation

Directed multigraph G = (V, E). Nodes are OSM junctions (lat/lon). Edges are directed road segments with `road_id`, length, class, lanes, free-flow speed, capacity, storage, `oneway`, `routable`. One-way restrictions come from direction. Closed edges get capacity 0 and are excluded from routing. Turn restrictions are **not** modelled (documented limitation). The simulation subnetwork has 517 edges, 367 nodes and 53.97 km and is strongly connected; 148 of its edges are shorter than 20 m.

## 27. Traffic simulation design

Path-based spatial-queue fluid model (`scripts/generation/queue_model.py`, reused as the Phase 3 engine):

* Per 30 s substep: running vehicles advance with a lag of free-flow time adjusted by density; outflow ≤ capacity x Δt; entry ≤ available storage (spillback); partial FIFO relaxation on multi-lane edges; closures divert waiting vehicles; gridlock release after 10 min of low throughput.
* Edge travel time by Little's law (occupancy / outflow), capped at 3,600 s.
* Conservation is verified per edge and network-wide (maximum residual 0.002 vehicles per edge-interval; network balance error < 1e-7 vehicles).

Simulation flow diagram: [architecture §4](docs/architecture.md).

## 28. Routing algorithms

| Algorithm | Use | Prio |
|---|---|---|
| Dijkstra on time-dependent predicted travel times | Fastest / shortest baselines and core routing | P0 |
| A* (haversine / v_max heuristic) | Latency optimisation | P1 |
| Yen K-shortest + overlap ≤ 0.8 + detour ≤ 1.6 | Diverse alternatives (prototype implemented in `network_model.k_shortest_paths`) | P0 |
| Marginal-cost incremental assignment | Coordinated routing (§30) | P0 |

## 29. Mathematical formulations

* BPR: T(v) = t0 [1 + α (v/c)^β], α = 0.15, β = 4 (provisional, uncalibrated for Dhaka).
* Marginal cost: MC(v) = T(v) + v T'(v) = t0 [1 + α(1 + β)(v/c)^β].
* System objective: min TSTT = Σ_e Σ_τ v_eτ · T_e(v_eτ).
* Fairness: ETA(p*) ≤ (1 + ε) ETA(p_fast), ε ∈ {0, 0.10, 0.20} by mode, default 0.15 in experiments.
* Score: score(p) = w_n MCC~ + w_i ETA~ + w_r Risk~ + w_d Dist~ (min-max normalised within the candidate set), Risk = Σ_e max(0, v/c - 0.9) len_e.
* Overlap: overlap(p, q) = Σ_{e∈p∩q} len_e / Σ_{e∈p} len_e.
* Improvement (%) = (Baseline - Proposed) / Baseline x 100.

Derivations and parameter choices: [algorithms §4-9](docs/algorithms.md).

## 30. Network-level optimisation

```text
for each request r (shuffled, 30-s batches):
    P = diverse_k_shortest(r, K=4) minus paths with closed edges at predicted entry time
    for p in P: ETA[p] = Σ T_e(B + U), MCC[p] = Σ MC_e(B + U)     # B: predicted background, U: anticipated TransitIQ load
    F = {p : ETA[p] ≤ (1+ε) min ETA}                               # hard fairness cap
    p* = argmin_{p∈F} score(p);  U[e, bin] += 1 for e in p*
```

Because U is updated after each assignment, a shared alternative becomes more expensive with each request, which answers Q3. This is an incremental heuristic, not a proven global optimum. The full pseudocode is in [algorithms §6](docs/algorithms.md).

## 31. Fairness constraints

Hard detour cap per request; per-session detour credit (a user who absorbed > 5 % gets ε = 0 next time within 24 h); `fairness_fallback` flag when no alternative qualifies. Reported metrics: predicted vs realised detour distribution (P50/P95/max), share of travellers with detour > 10 %, and constraint violations. Strategy E (coordinated without the fairness cap) isolates the cost of fairness.

## 32. Prediction model

Targets: speed at t+1, t+3, t+6 intervals (5/15/30 min), plus travel time and congestion level (0-3) at 15 min. Models in order: persistence, historical average (same slot, same day type, earlier days only), linear regression, random forest, **XGBoost (primary)**, one model per horizon. Fallback chain when inputs are missing or stale: XGBoost -> historical average -> neighbour mean -> persistence, with a `reliability` flag.

## 33. Feature engineering

31 columns in `traffic_features.parquet` (2 keys + 29 features; [data dictionary](docs/data_dictionary.md)): current observed speed, speed ratio, flow, queue and utilisation; speed lags (5, 10, 15 min) and flow lag (5 min); rolling past means (15, 60 min); same-slot history from earlier days only; upstream/downstream neighbour speed-ratio means and downstream queue mean (sparse adjacency); incident, closure and rain indicators; observation-missing flag; hour sin/cos, day of week, weekend, peak hour; static road type, free-flow speed, capacity, lanes, length. Targets (7 columns): speed at 5/15/30 min, travel time and congestion level at 15 min. Simulator-internal columns (true queue, internal inflow/outflow) are excluded and this is checked by the validator.

## 34. Model evaluation

Chronological split: train days 1-21 (3,123,714 rows), validation days 22-25 (592,482), test days 26-30 (744,480), with a 6-interval (30 min) gap so targets never cross a boundary (verified). Metrics: MAE and RMSE (km/h) per horizon, macro-F1 for congestion level, MAE on congested and incident subsets, ablations (no neighbour, no history, no incident features), and MAE vs missing rate (S08). [evaluation §6](docs/evaluation.md).

## 35. Incident handling

Incident types: minor/major accident, breakdown, road works and closure, each with a capacity multiplier and duration (3 per day on average in the generator). Effects: capacity reduction in the queue model, closure -> capacity 0, inflow blocked and waiting vehicles diverted (validated: 52 closed rows, 0 inflow). In the app: `POST /api/incidents` takes effect at the next substep, the router excludes closed edges immediately, and predictions are marked `reliability = low` on and near the incident.

## 36. Dynamic rerouting

Every 5 simulated minutes, active trips are re-evaluated. Reroute only if the saving is ≥ max(2 min, 10 % of remaining ETA) and the last reroute was ≥ 5 min ago. Closures ahead and emergency vehicles (S12) always trigger a reroute. Hysteresis prevents oscillation between near-equal routes.

## 37. Frontend pages and components

| Page | Key components | Prio |
|---|---|---|
| 1 Command Center | Map with congestion colours, KPI tiles (active vehicles, average speed, average travel time, congestion index, incidents), predicted-congestion toggle, simulation controls | P0 |
| 2 Route Planner | Origin/destination picker, mode switch, route cards (ETA, detour, explanation), predicted congestion along each route | P0 |
| 3 Traffic Forecast | Current / 5 / 15 / 30 min layers, time slider, reliability legend | P1 |
| 4 Digital Twin | Two synchronised maps (baseline vs TransitIQ), start/pause/reset/replay/speed, add accident, close road, rush hour, rain, adoption %, missing data | P0 |
| 5 Analytics | Travel time, queue, throughput, fairness histograms, scenario table, CSV export | P0 |
| 6 Incident Management | Road picker, accident/capacity/closure/restore, duration, impact view | P0 |
| 7 What-If | Hypothetical restrictions and policies | P2 |

Design principles: operations-dashboard density without decoration; colour-blind-safe sequential congestion palette with a text label for every level; no fake metrics (every number comes from the API); responsive layout; map first.

## 38. Backend modules

| Module | Responsibility |
|---|---|
| `backend/api` | FastAPI routers, auth, rate limits, error format |
| `backend/schemas` | Pydantic request/response models |
| `backend/services` | Network loader, traffic state store, prediction service, simulation runner |
| `backend/routing` | Time-dependent Dijkstra/A*, K alternatives, coordinator, fairness, stability |
| `backend/analytics` | KPI computation, experiment runner, CSV export |
| `simulation/engine` | Live step-able queue engine (from `queue_model.py`) |
| `ml/` | Feature loading, training, evaluation, model registry |

## 39. API specifications

Endpoints: `GET /api/health`, `GET /api/network`, `GET /api/traffic`, `POST /api/routes`, `GET /api/predictions`, `POST /api/simulation/{start,pause,reset,step}`, `POST /api/incidents`, `DELETE /api/incidents/{id}`, `GET /api/analytics`, `POST /api/experiments`, `GET /api/experiments/{id}`, `WS /ws/traffic`. Schemas, validation, errors, units and freshness: [docs/api_specification.md](docs/api_specification.md).

## 40. Storage architecture

| Data | Store | Why |
|---|---|---|
| Road network | GraphML (raw), Parquet + GeoJSON (processed) | Reproducible, fast load, map-ready |
| Historical traffic, features | Parquet (row groups per day) | Columnar, compressed, chunked reads |
| Live state | In-memory NumPy arrays | 517 edges; microsecond updates |
| Runs, incidents, experiments | SQLite | Zero setup, transactional |
| Models | Files in `ml/models/` with metadata JSON | Simple registry |

Migration path: PostgreSQL + PostGIS, Redis for live state, task workers ([architecture §12](docs/architecture.md)).

## 41. Security and privacy

* Admin bearer token (from the `TRANSITIQ_ADMIN_TOKEN` environment variable, never committed; `.env.example` only) for incidents, simulation control and experiments.
* Pydantic validation for every input: coordinates inside the simulation bbox, known `road_id`s, parameter limits (speed 1-600, steps 1-288, multiplier 0-1, duration 5-480 min, alternatives 1-5).
* Rate limiting (120 requests/min per client by default); request body size limits; CORS restricted to the frontend origin.
* Data integrity: SHA-256 manifest; read-only data directory at runtime.
* Privacy: no real location histories; anonymous simulated vehicle ids; `session_id` is optional and opaque; logs contain no coordinates linked to people.

## 42. Error handling

| Failure | Detection | System response | Fallback | Verification test |
|---|---|---|---|---|
| Missing observation | NaN / `quality=missing` | Estimate with source flag | History -> neighbours -> persistence | S08, unit test |
| Stale data | `data_age_s` > 600 | `stale=true`, UI warning | Use prediction from the last good state | Clock-skew test |
| Model file missing or corrupt | Load error at startup | Health shows `model_loaded=false` | Historical-average predictor | Delete-model test |
| No route (closures) | Empty candidate set | 200 with `NO_ROUTE` and reason | Suggest the nearest reachable node | Closure-all-paths test |
| Disconnected origin/destination | Snap distance > 400 m or no path | 422 `OUT_OF_COVERAGE` | - | Coordinate test |
| Invalid road id | Lookup miss | 404 `UNKNOWN_ROAD` | - | API test |
| WebSocket drop | Missed heartbeat | Client reconnects with backoff | Resync snapshot; REST polling | Kill-socket test |
| Simulation divergence/gridlock | Throughput below 10 % of capacity | Gridlock release (as in the generator) | Reset to seed | S05/S07 runs |
| Overload | Latency/429 counters | Rate limit, batch queue | Degrade to precomputed alternatives | Locust |
| Data source down (OSM/Zenodo) | HTTP error | Use cached raw files | `--offline` | Offline rebuild |
| Dependency failure | Import error | Clear startup message | Pinned `requirements.txt` | Fresh-venv install |
| Demo machine/network failure | - | Offline mode | Recorded video + static results | Rehearsal |

## 43. Testing strategy

* **Implemented (Phase 1)**: 18 pytest tests (road attributes, queue model on a toy network, features, dataset integration) - all pass; 49 dataset validation checks - all pass; 8 scenario smoke runs.
* **Planned**: unit tests for routing (closed edges never used, fairness cap holds, overlap filter), API contract tests (FastAPI TestClient), simulation determinism after reset, ML leakage tests on training code, Locust load test, frontend component/e2e smoke tests, and failure-mode tests from §42.

## 44. Research experiments

Strategies: A shortest distance, B current fastest, C predicted fastest (uncoordinated), **D TransitIQ coordinated predictive with fairness**, E coordinated without fairness (ablation). Scenarios S01-S12 (normal, morning/evening rush, accident, closure, rain, surge, missing observations, delayed information, prediction error, partial adoption, emergency vehicle). Paired design: same demand, incidents and seeds (42, 43, 44); warm-up excluded; unfinished trips counted with their accumulated time plus a drain-down period (no survivorship bias). Design: [docs/evaluation.md](docs/evaluation.md). **No results exist yet.**

## 45. Performance metrics

TSTT; mean, median and P95 travel time; total waiting time; maximum and mean queue; completed and unfinished trips; throughput; total distance; overloaded-road duration (v/c > 1); realised individual detour; fairness violations; prediction MAE/RMSE; route latency; API P95 latency; memory and CPU. Uncertainty: mean ± sd across seeds and paired differences.

## 46. Scalability strategy

Precomputed candidate paths per OD zone pair; vectorised edge-state arrays; batch assignment in 30 s windows; caching of predictions per step; async FastAPI with the simulation in a background task. Future: Redis state, multiple workers with sharded OD batches, PostGIS for larger networks, a streaming ingest for real feeds, and contraction hierarchies for city-scale routing.

## 47. Deployment strategy

Hackathon: local run (`uvicorn` + `vite` or a built static frontend served by FastAPI), a one-command start script, and an optional `docker compose` with two services. Everything works offline from repository files plus the rebuilt local parquet. No cloud deployment or paid services.

## 48. Repository organisation

```text
transitiq/
├── plan.md, README.md, requirements.txt, .env.example
├── config/data_pipeline.yaml          # all pipeline parameters
├── scripts/                           # Phase 1 pipeline (download, preprocessing, generation, validation, prepare_data.py)
├── datasets/{raw,processed,synthetic,samples,validation}/
├── simulation/{scenarios,engine,demand,configuration}/
├── backend/{api,routing,services,schemas,analytics}/   # Phase 2+
├── ml/{features,training,models,evaluation}/           # Phase 4
├── frontend/                                           # Phase 6
├── experiments/{configurations,results}/               # Phase 8
├── docs/                              # research, architecture, algorithms, ...
├── tests/                             # pytest
└── notebooks/
```

## 49. Development milestones

| Phase | Milestone | Status |
|---|---|---|
| 1 | Research, foundation, datasets | **Done** |
| 2 | Road graph service, backend foundation, routing engine | Next |
| 3 | Vehicle simulation and traffic state management | Planned |
| 4 | Prediction model training and evaluation | Planned |
| 5 | Coordinated optimisation and fairness-aware routing | Planned |
| 6 | Frontend dashboard and interactive map | Planned |
| 7 | Real-time integration and side-by-side simulation | Planned |
| 8 | Testing, experiments and performance evaluation | Planned |
| 9 | Deployment, documentation and presentation | Planned |

Time budget, parallel tracks and feature freeze: [docs/development_roadmap.md](docs/development_roadmap.md).

## 50. Parallel team responsibilities

| Team size | Allocation |
|---|---|
| 3 | D1 backend + routing + coordinator (2, 5); D2 simulation + ML + experiments (3, 4, 8); D3 frontend + integration + presentation (6, 7, 9) |
| 4 | D1 (2, 5); D2 simulation + WebSocket + side-by-side (3, 7); D3 frontend (6); D4 ML + experiments (4, 8) |
| 5 | As for 4, plus D5 on testing, failure modes, load test, docs and the presentation (8, 9) |

Phases 2, 3 and 4 start in parallel; the frontend starts on mock JSON that follows the API spec.

## 51. Prioritised development checklist

Every feature below lists priority, dependencies, input, output, module, acceptance criteria, testing approach, estimated effort and status.

| ID | Feature | Prio | Depends on | Input | Output | Module | Acceptance criteria | Testing | Effort | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| D1 | OSM network collection and processing | P0 | - | OSM via Overpass | road_edges/nodes, sim subnetwork | `scripts/preprocessing` | Connected, ≥ 200 sim edges, landmarks covered | 13 network checks | done | ✅ Done |
| D2 | Synthetic traffic generator | P0 | D1 | Network, config, seed | historical_traffic etc. | `scripts/generation` | Conservation, closures, determinism | 22 traffic checks, unit tests | done | ✅ Done |
| D3 | Features and split | P0 | D2 | historical_traffic | features, targets, split manifest | `scripts/preprocessing` | No leakage, chronological | 12 feature/split checks | done | ✅ Done |
| D4 | Scenarios S01-S12 | P0 | D2 | Scenario YAML | Scenario files, smoke runs | `simulation/scenarios` | Valid references; S01-S08 run | 2 checks + smoke runs | done | ✅ Done |
| B1 | Backend skeleton + health/network/traffic | P0 | D1 | Processed files | REST responses | `backend/api`, `services` | Contract matches spec; P95 < 200 ms | TestClient | 3 h | ⬜ Planned |
| R1 | Time-dependent routing + K alternatives | P0 | B1 | OD, time, edge times | Routes with ETA/detour | `backend/routing` | Closed edges never used; ≥ 2 alternatives on demo corridors | Unit tests | 3 h | ⬜ Planned (prototype in `network_model.py`) |
| S1 | Live simulation engine + reset | P0 | D2 | Scenario, seed, strategy | Edge states per step | `simulation/engine` | Deterministic; 1 h < 30 s | Determinism test | 3 h | ⬜ Planned |
| I1 | Incident API | P0 | S1 | Incident request | Capacity change | `backend/api` | Next substep effect; closure inflow 0 | API + sim test | 1 h | ⬜ Planned |
| M1 | Baselines + XGBoost 5/15/30 | P0 | D3 | Features | Model files, metrics | `ml/` | Metrics reported vs persistence | Holdout test, leakage test | 4 h | ⬜ Planned |
| M2 | Prediction service + fallback | P0 | M1, S1 | Live state | `/api/predictions` | `backend/services` | Fallback when model missing | Failure test | 1 h | ⬜ Planned |
| C1 | Coordinator with fairness cap | P0 | R1, M2 | Request batch | Assigned routes | `backend/routing` | Cap never exceeded; U updated per request | Unit tests | 4 h | ⬜ Planned |
| F1 | Command Center + map | P0 | B1 | GeoJSON, states | Map page | `frontend` | Renders 517 edges with live colours | Smoke test | 3 h | ⬜ Planned |
| F2 | Route Planner | P0 | R1/C1 | OD click | Route cards | `frontend` | Shows ETA/detour/explanation | e2e | 2 h | ⬜ Planned |
| F3 | Digital Twin side-by-side | P0 | S1, C1, W1 | Scenario | Two synced maps | `frontend` | Identical inputs both sides | Manual + replay check | 3 h | ⬜ Planned |
| F4 | Analytics + CSV | P0 | E1 | Run results | Charts, CSV | `frontend`, `backend/analytics` | Numbers match API | Snapshot | 2 h | ⬜ Planned |
| W1 | WebSocket frames | P1 | S1 | Steps | Frames | `backend/api` | Reconnect + resync | Kill-socket test | 1.5 h | ⬜ Planned |
| E1 | Experiment runner A-E x S01-S12 x 3 seeds | P0 | C1, S1 | Config | Results tables | `experiments/`, `backend/analytics` | One-command reproducible | Re-run equality | 3 h | ⬜ Planned |
| F5 | Forecast page | P1 | M2 | Predictions | Layers + slider | `frontend` | Reliability shown | Smoke | 1.5 h | ⬜ Planned |
| F6 | Incident page | P0 | I1 | Road click | Incident created | `frontend` | Effect visible next step | e2e | 1.5 h | ⬜ Planned |
| L1 | Load test | P1 | B1, C1 | Locust script | Latency report | `tests/load` | P95 < 500 ms documented | Locust | 1 h | ⬜ Planned |
| P1 | Pareto/multi-objective analysis | P1 | E1 | Weight sweep | Pareto plot | `experiments` | Front plotted | - | 1 h | ⬜ Planned |
| X1 | What-If page | P2 | F3 | Policies | Comparison | `frontend` | - | - | 2 h | ⬜ Optional |
| X2 | SUMO cross-check | P2 | D1 | Network | Comparison | `simulation` | Qualitative agreement | - | 3 h | ⬜ Optional |
| X3 | Turn restrictions, CTM, PPCA imputation, real feeds | P3 | - | - | - | - | - | - | - | ⬜ Future |

## 52. Acceptance criteria

The final submission is acceptable when: (1) the demo flow in §58 runs end to end offline; (2) routes never use closed edges (tested); (3) the fairness cap holds for every TransitIQ assignment (tested); (4) experiments A-E on at least S01, S02, S04, S05 over 3 seeds are reproducible from one command, and results are reported whatever the outcome; (5) the forecasting model is compared with persistence and historical average on the test split; (6) all docs reflect the actual state; (7) no secrets, oversized files or AI attribution are in the repository.

## 53. Risk assessment

| Risk | Prob. | Impact | Mitigation |
|---|---|---|---|
| Coordination shows small or no gain because synthetic congestion is mild (level 3 = 1.85 %) | Medium | High | Evaluate peak and incident scenarios; raise demand within feasibility for experiments; report honestly |
| Frontend time overrun | High | High | MVP page set; prebuilt GeoJSON; mock-first |
| ML barely beats persistence | Medium | Medium | Report it; focus on incident subsets and 30-min horizon |
| Integration bugs late at night | Medium | High | Feature freeze 08:00, 25 Dec |
| Simulation too slow in the side-by-side view | Low | Medium | 517 edges vectorised; reduce frame rate |
| Judges question synthetic data | High | Medium | Clear labelling, DhaTraX calibration, limitations slide |

## 54. Fallback strategies

* MVP if fewer than 12 h remain: network + traffic + routes (fastest vs cooperative), one XGBoost model + persistence, map page, S04 comparison B vs D on 3 seeds; drop WebSocket (polling), the experiment API (CLI), Pareto, load test and S09-S12 ([roadmap](docs/development_roadmap.md)).
* Demo: recorded video plus static results if live fails.
* ML: historical-average predictor if training fails.
* Simulation: precomputed replay files if live stepping fails.

## 55. Known limitations

*Phase 1.5 note:* the list below describes V1. The current limitations of the recommended V2 dataset are in §63.7 and [docs/dataset_limitations.md](docs/dataset_limitations.md).

* Synthetic traffic is milder than real Dhaka: long-link speeds stay near free flow (weekday 08-11 median 33.7 km/h; DhaTraX daytime median 11.4 km/h). Calibration selected the highest *feasible* demand (145,000 trips caused > 3 % gridlock diversion).
* Attributes are class-based estimates (all capacities, all free-flow speeds, 22 % of sim-network lanes).
* No turn restrictions, signals, mixed-vehicle PCUs, buses, rickshaws or pedestrians.
* BPR parameters are provisional (US-derived).
* Zones, profiles and events are assumptions, not observed OD data.
* All ML and routing results will be valid for the simulated environment only.

## 56. Future development

Calibrate against more real data (DhaTraX extensions, RSTP surveys, agency feeds); mixed-traffic PCU modelling; turn restrictions and signals; a CTM/mesoscopic upgrade; spatio-temporal GNNs once real data exist; PostGIS/Redis and city-wide coverage; integration with operator systems; a mobile traveller app; a privacy-preserving real-data ingest.

## 57. Ten-minute presentation plan

| Min | Content |
|---|---|
| 0-1 | Problem: Dhaka congestion, selfish routing moves congestion (Q1) |
| 1-2 | Research basis: UE vs SO, marginal cost, fairness |
| 2-3 | Data: real OSM network, DhaTraX calibration, synthetic traffic honestly labelled; 49/49 checks |
| 3-4 | Architecture and the coordinator algorithm |
| 4-7 | Live demo (§58) |
| 7-9 | Results: measured TSTT, travel time, queue, detour distribution, prediction MAE vs baselines, with uncertainty |
| 9-10 | Limitations, scalability path, ask |

## 58. Live demonstration plan

1. Command Center at 08:00 weekday (S02): congestion builds on Bijoy Sarani.
2. Forecast page: the 30-min layer shows where it is heading.
3. Route Planner: Shyamoli -> Mohakhali, 3 alternatives, recommended route with its detour and explanation.
4. Digital Twin: start baseline vs TransitIQ with identical seeds; add an accident on Bijoy Sarani; watch the baseline pile onto one alternative while TransitIQ spreads load.
5. Analytics: TSTT and P95 detour for this run, then the 3-seed experiment table.
6. Backup: recorded video and static tables if anything fails.

## 59. Potential judge questions and answers

| Question | Answer |
|---|---|
| Is the traffic data real? | Road geometry is real (OSM). Traffic is synthetic, from a calibrated queue model. The only real Dhaka traffic measurements used are DhaTraX, for calibration. Every file is labelled. |
| Why not Google Maps traffic? | Its terms do not allow scraping, and it is not an open dataset. |
| Why not SUMO? | A custom vectorised model is deterministic, fast (30 days in about 5 minutes) and fully understood by the team. SUMO is the optional cross-check. |
| How do you avoid sending everyone to the same alternative? | Anticipated load: each assignment raises the marginal cost of its edges for the next request (§30). |
| Is it fair to the individual? | Hard cap ETA ≤ (1+ε) x fastest, per-session detour credit, and the realised detour distribution is reported. |
| Isn't evaluation circular? | No: the optimiser uses BPR costs, but results are measured in the independent dynamic queue simulator. |
| How good is the prediction? | Reported against persistence and historical average on a chronological test split with a gap. No result is claimed before it is measured. |
| What about missing data? | Observation layer injects 1.5 % random missing data plus outages; the fallback chain and missingness features are tested in S08/S09. |
| Does it scale? | 517 edges now; the path to larger networks is precomputed candidates, A*/CH, Redis state and sharded batches (§46). |
| What is the biggest weakness? | Mild synthetic congestion and estimated attributes (§55). |
| What did AI tools do? | Assisted with search, drafting and code. The team verified the sources and ran and validated all outputs ([compliance](docs/competition_compliance.md)). |

## 60. References

Main references (full verified list with DOIs in [docs/research.md](docs/research.md)):

1. Wardrop, J. G. (1952). Some theoretical aspects of road traffic research. doi:10.1680/ipeds.1952.11259
2. Roughgarden, T., Tardos, É. (2002). How bad is selfish routing? J. ACM. doi:10.1145/506147.506153
3. Braess, D., Nagurney, A., Wakolbinger, T. (2005). On a paradox of traffic planning. Transp. Sci. doi:10.1287/trsc.1050.0127
4. Jahn, O., Möhring, R. H., Schulz, A. S., Stier-Moses, N. E. (2005). System-optimal routing of traffic flows with user constraints. Oper. Res. doi:10.1287/opre.1040.0197
5. Eikenbroek, B., Still, G., van Berkum, E. (2022). Improving the performance of a traffic system by fair rerouting of travelers. EJOR. doi:10.1016/j.ejor.2021.06.036
6. Daganzo, C. F. (1994). The cell transmission model. Transp. Res. B. doi:10.1016/0191-2615(94)90002-7
7. Peeta, S., Ziliaskopoulos, A. K. (2001). Foundations of dynamic traffic assignment. Netw. Spat. Econ. doi:10.1023/A:1012827724856
8. Yen, J. Y. (1971). Finding the K shortest loopless paths in a network. Manage. Sci. doi:10.1287/mnsc.17.11.712
9. Boeing, G. (2017). OSMnx. CEUS. doi:10.1016/j.compenvurbsys.2017.05.004
10. Vlahogianni, E. I., Karlaftis, M. G., Golias, J. C. (2014). Short-term traffic forecasting. Transp. Res. C. doi:10.1016/j.trc.2014.01.005
11. Chen, T., Guestrin, C. (2016). XGBoost. KDD. doi:10.1145/2939672.2939785
12. Protim Roy, A., Enam, A. (2026). DhaTraX. Zenodo. doi:10.5281/zenodo.22157752
13. Sheffi, Y. (1985). Urban Transportation Networks. Prentice-Hall.

## 61. Current implementation status

Phase 1 acceptance checklist:

- [x] Existing workspace inspected
- [x] Correct project directory established (`e:\transitiq`)
- [x] Existing repository reused and connected to the authorised remote
- [x] Git identity verified (existing configuration, unchanged)
- [x] Repository safety configuration prepared (`.gitignore`, `.gitattributes`, `.env.example`, local excludes)
- [x] Original problem statement reviewed
- [x] Relevant research completed
- [x] Verified references documented (26 source rows)
- [x] Comprehensive plan.md created
- [x] Architecture documented
- [x] Algorithm design documented
- [x] Requirements traceability matrix created
- [x] Real road network downloaded
- [x] Road network cleaned
- [x] Missing road attributes addressed (estimated, with provenance)
- [x] Road network connectivity checked
- [x] External traffic datasets investigated
- [x] Suitable external dataset collected (DhaTraX, CC BY 4.0)
- [x] Synthetic demand generator implemented
- [x] Historical traffic dataset generated (4,466,880 rows)
- [x] Incident scenarios created (12)
- [x] ML feature pipeline prepared
- [x] Chronological data splits prepared
- [x] Dataset schemas documented
- [x] Dataset licensing documented
- [x] Dataset manifest generated
- [x] Dataset checksums generated
- [x] Automated validation executed (49/49)
- [x] Relevant tests executed (18/18)
- [x] Validation reports saved
- [x] Reproduction commands verified
- [x] README completed
- [x] Development roadmap completed
- [x] Appropriate files committed
- [x] GitHub synchronisation verified
- [x] Local project files verified
- [x] Remaining limitations documented
- [ ] **Partial:** congestion realism. The demand level is calibrated, but synthetic speeds remain well above DhaTraX levels (§55).

Not implemented (later phases): backend API, routing coordinator, live simulation engine, ML models, frontend, experiments, load tests.

## 62. Next phase instructions

Phase 2 order:

1. Create `backend/` FastAPI app with settings from environment variables, error format and auth dependency ([API spec](docs/api_specification.md)).
2. Network service: load `datasets/processed/road_edges.parquet` and `sim_edges.geojson` once; index by `road_id` and `sim_edge_index`.
3. `GET /api/health`, `GET /api/network`, `GET /api/traffic` (serve a replay of `historical_traffic.parquet` until the live engine exists).
4. Routing: time-dependent Dijkstra on edge travel times, then K diverse alternatives reusing `scripts/generation/network_model.py` logic; `POST /api/routes` for modes fastest and shortest.
5. Tests: TestClient contract tests; closed-edge exclusion test; coordinate and road-id validation tests.
6. In parallel: Phase 3 (wrap `QueueModel.run_interval` as a step-able engine with deterministic reset) and Phase 4 (train baselines and XGBoost on `split_manifest.json`).
7. Do not change Phase 1 data or validation thresholds to suit later results; regenerate with `python scripts/prepare_data.py --seed 42` if the local parquet files are missing.

## 63. Phase 1.5: dataset audit, calibration and V2 dataset

Plan and status: [docs/phase_1_5_plan.md](docs/phase_1_5_plan.md). Completion report with the readiness assessment and the acceptance checklist: [docs/phase_1_5_completion_report.md](docs/phase_1_5_completion_report.md).

### 63.1 Actual Phase 1 findings (independent audit of V1)

* Structure: 4,466,880 rows x 37 columns, 0 duplicate (timestamp, road) pairs, complete 517 x 8,640 grid. All 39 V1 files still match their Phase 1 checksums ([audit](docs/audits/phase1_dataset_audit.md)).
* Sensor speeds: median 34.2 km/h, median speed ratio 0.995, congestion level 97.8 % free. The hourly median varies by only 0.6 km/h, and incidents have no visible effect.
* Network: 517 edges, 54.0 km, strongly connected. 180 edges are shorter than 25 m, there are 16 OSM signal nodes, and lanes are imputed on 22 % of edges. 65 edges disconnect zone pairs when closed. 119 of 650 OD pairs have a single candidate path ([network audit](docs/audits/road_network_audit.md)).
* DhaTraX: 3 signalized approaches on 3 single days. The comparable measure is the space-mean speed q/k, with a median of 5.95 km/h. The 11.4 km/h value used in Phase 1 is a spot speed and is not comparable ([verification](docs/audits/dhatrax_verification.md)).
* Features: no temporal leakage. Two targets are derived from the speed target. The queue feature is privileged, being the exact simulator queue. In V1, a road's constant free-flow speed predicts the 15-min target almost as well as persistence ([leakage audit](docs/audits/feature_leakage_audit.md)).

### 63.2 Confirmed issues

1. **V1 congestion was a numerical artefact** ([root cause](docs/audits/gridlock_root_cause.md)).
   * The V1 engine ignored the time vehicles were held between 30 s updates.
   * As a result, the network space-mean speed was 8.6 km/h while the sensor layer reported 34 km/h.
   * Results also depended on the timestep: 2.7 km/h at 60 s, 15.3 km/h at 5 s.
   * The engine deleted 2,217 vehicles in 30 days and left 8 of 30 days unrecovered at midnight.
   * With the same capacities and demand, the V2 engine runs at 32.4 km/h.
2. No intersection delay was modelled.
3. Sub-25 m edges had storage and update latency.
4. The congestion label was almost constant.
5. The DhaTraX comparison used non-comparable quantities.

### 63.3 Corrected issues

* **V2 engine** (`scripts/generation/queue_model_v2.py`):
  * 10 s substeps and ring-buffer running time
  * junction connectors with zero storage
  * fixed-time signals on 22 OSM-signalized and 51 inferred approaches
  * Little's-law travel time, split into running time, signal delay and queue delay
  * stuck-vehicle forcing instead of deletion
* **Separate ground truth:** `true_*` columns, which are never used as features.
* **Labels and features:** five-class congestion label for observed and true speed, plus an observation-age feature.
* **Tests:** 16 engine regression tests and 7 dataset tests. The V1 generator path is unchanged.

### 63.4 Calibration methodology

* **Target:** DhaTraX space-mean speed and flow on comparable simulated approaches (signalized trunk/primary, ≥ 40 m, weekday 07-19).
* **Score:** |Δ median| ÷ IQR for speed and for flow, plus the speed Wasserstein distance ÷ IQR.
* **Feasibility rule**, fixed before the runs: ≤ 1 % of trips unfinished at midnight.
* **Search:** 27 staged runs over demand, signal cycle, green scale and saturation flow; 3 seeds; leave-one-site-out checks.
* **Selected:** demand 0.5x (65,000 base trips/day), cycle 240 s, green 1.0, saturation 1.0. Score 3.15 (sd 0.03).
* **Unresolved flow gap:** simulated approach flow is about 270 veh/h against 1,776 observed.

Report: [docs/calibration_report.md](docs/calibration_report.md).

### 63.5 Selected dataset version and road network

* **V2 is recommended** for Phase 2, with the documented limitations.
* **V1 stays reproducible** and is still the default of `prepare_data.py`.
* **Commands:**
  * `python scripts/prepare_data.py --version v2 --seed 42`
  * `python scripts/prepare_data.py --version v1 --seed 42`
* **Road network:** unchanged. It is the 517-edge, 54.0 km simulation subnetwork of the OSM graph.

Comparison: [docs/dataset_v1_vs_v2.md](docs/dataset_v1_vs_v2.md).

### 63.6 Final V2 dataset statistics (seed 42, 30 days)

| item | value |
|---|---|
| historical traffic | 4,466,880 rows x 49 columns |
| features / targets | 32 features + 2 keys / 7 targets + 2 keys |
| trips | 1,816,967 generated, 1,815,938 completed, 152 unfinished at the end, 0 deleted |
| comparable approach speed | median 7.5 km/h (DhaTraX 5.95; V1 35.5) |
| comparable approach flow | median 264 veh/h (DhaTraX 1,776; V1 612) |
| network space-mean speed 07-19 | 17.4 km/h (weekday 08-10: 16.8) |
| congestion classes | free 67.7 %, light 9.7 %, moderate 7.8 %, heavy 6.5 %, severe 6.8 %, unknown 1.6 % |
| recovery | every day; median 127.5 min after 19:00 |
| validation | 47 checks, 0 failed |
| tests | 41 passed |
| generation time | 905 s |

### 63.7 Remaining limitations

* One observed source: 3 approaches on 3 days, with unvalidated camera measurements and no independent holdout.
* Approach flows are 15 % of the observed level.
* Signalized approaches are equally slow at night and at the peaks, because fixed-time signal delay dominates. The temporal signal for forecasting is therefore weak: hour features have |ρ| ≤ 0.004 with the 15-min target.
* Demand is half of V1's. At V1's demand the signalized network gridlocks.
* Capacities, free-flow speeds, 51 of 73 signal locations and all signal timings are estimated.
* Mixed traffic is represented by an average vehicle.
* The study area is a 54 km window.

Full list: [docs/dataset_limitations.md](docs/dataset_limitations.md).

### 63.8 Data requirements for later phases

* **Backend (Phase 2):**
  * Load `datasets/synthetic/v2/*` with `road_attributes_v2.parquet`, which gives control type and connector flag.
  * Serve `congestion_class` and keep `true_*` columns internal.
  * Rebuild the three local-only parquet files with the V2 command.
* **ML (Phase 4):**
  * Use `target_speed_15min` and `target_congestion_class_15min` as the primary targets.
  * Report results with and without `queue_vehicles` and `capacity_utilization`.
  * Exclude junction connectors from evaluation.
  * Compare against the persistence baseline (test MAE 1.64 km/h) and the same-slot baseline (1.45 km/h).
* **Routing and simulation (Phases 2-3):**
  * Step the V2 engine, using `junctions` and `demand` from `config/data_pipeline_v2.yaml`.
  * Keep demand at or below about 0.55x of V1's, because the network is bistable above it.
  * Smoke-run the 12 scenario files on the V2 engine before use.

### 63.9 Revised priorities

1. Phase 2 may start only when explicitly authorised. It then follows §62, using V2 data.
2. Before any claim about prediction quality, run the scenario smoke tests on V2 and agree on the evaluation subset that excludes connectors.
3. If new observed data becomes available, it goes to calibration first:
   * Counts or speeds at more sites, at night or on midblock roads.
   * Signal timing plans, which would address the static signal delay and the flow gap.
4. Mixed-traffic and turn-level modelling stay optional (P2) until observed class-specific data exists.
