# Requirements Traceability Matrix

Priority: P0 essential demo, P1 competitive, P2 advanced, P3 future. Status as of Phase 1 end (2026-12-24).

| Req. (source) | Proposed feature | Technical approach | Dataset | Module | Testing | Metric | Demo | Prio | Status |
|---|---|---|---|---|---|---|---|---|---|
| C1 Traffic prediction | 5/15/30-min speed and congestion forecasts | XGBoost vs historical average, persistence, LR, RF; leakage-safe features | traffic_features/targets, split_manifest | `ml/` | Chronological test, ablations, leakage checks | MAE, RMSE, F1, congested-subset MAE | Forecast page time slider | P0 | **Data ready**; model not trained |
| C2 Dynamic routing | Re-evaluate routes as conditions change | Time-dependent Dijkstra/A*, 5-min re-evaluation, stability rule | road_edges, live state | `backend/routing` | Unit tests; S04/S05 runs | Reroute count, regret | Route planner during an accident | P0 | Designed; path prototype implemented |
| C3 Network-level optimisation | Avoid shifting congestion to one alternative | Marginal-cost incremental assignment with anticipated load | candidate_paths, predictions | `backend/routing/coordinator` | Q3 experiment (S04/S05, adoption) | TSTT, overloaded road duration | Side-by-side digital twin | P0 | Designed |
| C4 Demand analysis | Temporal/spatial demand patterns | OD aggregation by hour/zone, heat maps | od_demand, demand_zones | `backend/analytics` | Profile checks | Peak ratios, top OD pairs | Analytics page | P1 | Data ready (synthetic) |
| C5 Road restrictions | Closures, accidents, restricted roads, capacity reductions | Capacity multipliers, closure exclusion, routable flag; one-way via directed graph | incidents, road_edges | simulation + routing | Closed-road inflow = 0 (validated); router unit test | Assignments through closed edges = 0 | Incident page | P0 | **Generator implemented and validated**; turn restrictions not supported |
| C6 Multi-objective optimisation | Time, distance, congestion, capacity, fairness | Hard constraints + normalised weighted score, Pareto plot | predictions | coordinator | Weight sensitivity | Pareto front, detour P95 | Mode switch (fastest/balanced/cooperative) | P1 | Designed |
| C7 Data quality | Missing/delayed/unreliable data | Missingness flags, fallback chain, staleness flags | historical_traffic (1.56 % missing), S08/S09 | features, API | S08/S09 experiments | MAE vs missing rate | Missing-data toggle | P0 | **Observation layer and features implemented** |
| C8 Scalability | Concurrent requests | Batching, precomputed candidates, Locust load test | - | backend | Locust | P95 latency, throughput | Load-test chart | P1 | Designed |
| T Road network representation | Directed multigraph with stable ids | OSMnx -> processed parquet/geojson | OSM | `scripts/preprocessing` | 49 validation checks | Connectivity, coverage | Map | P0 | **Done** |
| T Traffic information management | State store + API | numpy state arrays, SQLite | historical_traffic | backend/services | API tests | Freshness | Command center | P0 | Designed |
| T Congestion prediction | = C1 | | | | | | | P0 | Data ready |
| T Dynamic route optimisation | = C2 + C3 | | | | | | | P0 | Designed |
| T Alternative route comparison | K diverse routes with ETA/detour/explanation | Yen + overlap ≤ 0.8 | candidate_paths | routing | Corridor validation (3 alternatives each) | Diversity | Route planner | P0 | Prototype implemented |
| T Geospatial visualisation | MapLibre map, congestion colours | GeoJSON | sim_edges.geojson | frontend | Visual / e2e test | - | All pages | P0 | GeoJSON ready |
| T Analytics dashboard | KPIs, charts, CSV export | Recharts | experiment results | frontend + analytics | Snapshot tests | - | Analytics page | P0 | Designed |
| T Scenario performance evaluation | 12 scenarios x strategies x seeds | Paired experiments, independent loader | scenarios | experiments | Reproducibility | See evaluation.md | Results table | P0 | **Scenarios created and smoke-tested** |
| F1 Problem understanding | Root-cause analysis | Literature + Dhaka data | - | plan.md | Review | - | Slide 1-2 | P0 | Done |
| F2 Research | Verified sources | Crossref/DataCite-verified bibliography | - | docs/research.md | Link and DOI check | 26 source rows | Slide | P0 | Done |
| F3 Architecture | Diagrams + decisions | Mermaid | - | docs/architecture.md | Review | - | Slide | P0 | Done |
| F4 Working implementation | Prototype | Phases 2-7 | all | all | Tests | - | Live demo | P0 | Pending |
| F5 Intelligent component | Coordinated marginal-cost routing + ML forecasts | Algorithmic | - | routing, ml | Experiments | TSTT, MAE | Side-by-side | P0 | Pending |
| F6 Data validation | Sources, assumptions, limits | Manifest, quality report | all | datasets/validation | 49 checks | Pass rate | Slide | P0 | **Done** |
| F7 Testing | Normal, edge, failure cases | pytest + validation + scenarios | - | tests | 41 tests passing (Phase 1.5) | - | Slide | P0 | Phase 1 done; app tests pending |
| F8 Evaluation | Measured evidence | Paired experiments | - | experiments | - | evaluation.md | Results | P0 | Designed (no results yet) |
| F9 Security and reliability | Auth, validation, failure handling | Token auth, rate limits, fallbacks | - | backend | Failure-mode tests | - | Slide | P1 | Designed (plan.md §41-42) |
| F10 Future scalability | Production path | PostGIS, Redis, streaming | - | docs | - | - | Slide | P1 | Documented |
| Q1 Shortest worse for network? | Braess/UE-vs-SO demonstration | Strategy A/B vs D on corridors | scenarios | experiments | - | ΔTSTT | Slide + twin | P0 | Designed |
| Q2 Adapt to unusual patterns | Incident/out-of-distribution evaluation, residual-based reliability | Incident features, fallback | S04-S07 | ml | OOD test | MAE under incidents | Forecast page | P1 | Designed |
| Q3 Many users on same alternative | Anticipated-load coordination | §6 algorithms | S04/S05/S11 | coordinator | - | Overload duration | Twin | P0 | Designed |
| Q4 Multi-objective distribution | Pareto analysis | §9 algorithms | - | coordinator | - | Pareto front | Analytics | P1 | Designed |
| Q5 Prediction error vs route quality | Error injection sweep | S10 | - | experiments | - | Break-even error | Chart | P1 | Scenario created |
