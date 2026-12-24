# Competition requirements and feature traceability

Final audit of the integrated product (backend, eight-page web application, Docker image), 25 December 2026. Test counts and commands are in [final_project_completion_report.md](final_project_completion_report.md), sections S–U.

All traffic, demand, incident and emergency-request data is **synthetic** (V2.1). The road network, hospitals, facilities, restrictions and signal tags are real OpenStreetMap data. DhaTraX is the only real traffic measurement, and it is used for calibration only. Every operational and experimental traffic result below is a result on synthetic data.

Status classes: **Complete and verified** · **Complete with limitations** · **Partial** · **Experimental only** · **Deferred** · **Optional or future work**.

## Eight core challenges C1–C8

| ID | Challenge | Status | Implementation and page | Evidence | Remaining limitation |
|---|---|---|---|---|---|
| C1 | Traffic prediction | Complete with limitations | `ml/`, `backend/app/services/prediction.py`; Traffic Forecast page | Chronological evaluation, ablation, jitter, onset, uncertainty: `ml/evaluation/results/` | Synthetic ground truth only; no independent real holdout; signal-cycle aliasing (Issue 13) mitigated, not solved |
| C2 | Dynamic routing | Complete and verified | `backend/app/routing/graph.py`, `backend/app/services/routing.py`; Route Planner | Routing audit (`backend/docs/results/routing_audit.json`), route tests, e2e | Validated against the synthetic replay, not live traffic |
| C3 | Network-level optimisation | Complete with limitations | `backend/app/intelligence/`, `backend/app/services/impact.py`; Network Impact Lab, Digital Twin | `experiments/phase2b/results/`, `docs/network_optimization_report.md` | Aggregate fluid engine; 3–5 seeds per strategy cell |
| C4 | Demand analysis | Complete with limitations | `backend/app/services/analytics.py`, demand endpoints; Analytics & Research | Analytics tests, CSV exports | Demand is synthetic; weak daytime peak |
| C5 | Road restrictions | Complete and verified | Turn restrictions in the routing graph; operator incidents; Incidents page | Restriction and closure routing tests; routes are labelled "Respects turn rules and closures" | Only the restrictions mapped in OSM (25 turn restrictions, 499 road rules) |
| C6 | Multi-objective optimisation | Complete with limitations | Strategy F (ε = 0.15 detour cap), externality weight; Route Planner (Balanced / Cooperative), Research | `experiments/phase2b/results/q4_pareto.csv` | Flat trade-off (≤ 3.6 veh·h); about 1.8 % realised cap violations; no equity attributes |
| C7 | Data quality | Complete with limitations | Missing, stale and out-of-range handling in `backend/app/services/state.py` and the prediction guard; Forecast page shows degraded roads | Data-quality and OOD tests | Failure patterns are synthetic |
| C8 | Scalability | Partial | Single-process server; load test; performance investigation | `backend/docs/results/load_test.json`, `backend/docs/performance_investigation.md` | Throughput peaks at 16.3 req/s (50 clients) and falls to 8.4 req/s at 100 on a shared laptop; several processes not tested |

## Eight technical expectations

| Expectation | Status | Where | Limitation |
|---|---|---|---|
| Road network representation | Complete and verified | Turn-aware directed graph of 517 simulated segments; GeoJSON API; every map page | OSM-derived subnetwork (53.97 km) |
| Traffic information management | Complete with limitations | Replay state, quality flags, WebSocket updates; Command Center | Traffic values are a replay of synthetic history |
| Congestion prediction | Complete with limitations | 5/15/30-minute forecasts with likely range and reliability classes; Traffic Forecast | No independent real holdout |
| Dynamic route optimisation | Complete and verified | Fastest / Balanced / Cooperative modes, recheck with latest traffic; Route Planner | Synthetic conditions |
| Alternative route comparison | Complete and verified | Up to three diverse legal routes with time range, detour and congestion; Route Planner | Some trips have only one feasible route; this is reported |
| Geospatial visualisation | Complete and verified | MapLibre map with a bundled street layer (works offline) and optional OSM tiles; seven map pages | OSM background tiles need internet; the bundled layer is the fallback |
| Transportation analytics | Complete with limitations | Analytics & Research page: strategy comparison, adoption, value of prediction, scenario coverage, demand, bottlenecks, scalability, CSV downloads | Stored results from synthetic simulations |
| Multi-scenario evaluation | Complete with limitations | Digital Twin (live paired runs), stored multi-seed results, scenario coverage table | 10 scenarios have one-seed comparisons only; S11, S14 and S16–S18 partial in the twin |

## Five research questions

Short answers are on the Analytics & Research page; the full analysis is in `docs/research/research_questions_q1_q5.md`.

| ID | Question | Answer | Evidence and limitation |
|---|---|---|---|
| Q1 | Can individually shortest routes worsen network performance? | Yes, in simulation | On S02, shortest-distance routing (A) raises TSTT by 5.9 % against current behaviour at 50 % adoption (0 of 5 seeds better) and by 15 % at full adoption, 21 % worse than fastest-time routing (B). B at 50 % improves TSTT by 4.3 %. Synthetic aggregate engine. |
| Q2 | How does the system respond to unusual traffic patterns? | Partly answered | Accidents, closures, 1.1–1.2× demand, stale information and forecast errors are quantified over several seeds. Rain, waterlogging, surge, evening peak, weekend and multiple incidents have one-seed twin comparisons: F beat current behaviour in all 10, and was worse than B on S03 (+3.2 veh·h). `experiments/phase2b/hardening/results/scenario_coverage.csv`. |
| Q3 | What happens when many users choose the same alternative? | Answered in simulation | Gains flatten above 75 % adoption. Fixed diversion made total delay worse in 48 of 70 pairs; the median ΔTSTT rises from +9.6 veh·h (10 %) to +328.7 veh·h (100 %). Adaptive assess-before-divert: 4 better, 6 unchanged, 0 worse over 10 roads (one seed). |
| Q4 | Can multi-objective optimisation improve distribution while maintaining fairness? | Flat trade-off | The weight and cap move TSTT by ≤ 3.6 veh·h; the predicted cap holds, with about 1.8 % realised violations. D against B is not significant. No equity data. |
| Q5 | How do prediction errors affect routing quality? | Answered in simulation | The value of prediction is +55 veh·h at σ = 0 and −38.7 veh·h for C at σ = 0.3. Jitter-type residuals cost +3.3 % TSTT; a conservative fallback recovers it. Online same-slot predictor with injected error, not the served model. |

## Ten final evaluation requirements

| Requirement | Status | Evidence |
|---|---|---|
| Problem understanding | Complete | `plan.md`, `docs/research.md`, Dhaka data limitations |
| Research | Complete with synthetic-data caveats | `docs/research/`, Q1–Q5 analysis, Analytics & Research page |
| Architecture | Complete | `docs/architecture.md`, final report section B |
| Working prototype | Complete and verified | Eight-page web application on real API data; one-command start (`scripts/start_demo.py`); Docker image verified |
| Intelligent component | Complete with limitations | XGBoost forecasts with conformal ranges, coordinated and fair routing, adaptive diversion, emergency routing |
| Data validation | Complete | Dataset manifests, 47 V2.1 checks, integrity tests, canonical write guards |
| Testing | Complete and verified | Backend and repository pytest suites, frontend unit tests, Playwright end-to-end tests on desktop and phone viewports |
| Measurable evaluation | Complete with limitations | Paired experiments with confidence intervals, twin comparisons, diversion study; small seed counts |
| Security and reliability | Complete and verified | Token roles, rate limits, CSP, WebSocket origin and auth controls, failure-mode tests |
| Future scalability | Documented, not demonstrated | `backend/docs/performance_investigation.md` section 4 |

## Feature traceability F01–F24

| Feature | Status | Source | Page | API | Tests and evidence | Known limitation |
|---|---|---|---|---|---|---|
| F01 Road network | Complete and verified | `backend/app/routing/graph.py`, `scripts/build_context_layer.py` | All map pages | `GET /network`, `/network/zones`, `/network/facilities` | Routing audit; e2e map pages | OSM subnetwork; bundled context layer is display-only |
| F02 Traffic simulation | Complete with limitations | V2.1 engine (`scripts/generation/`), `backend/app/services/simulation.py` | Command Center (replay), Digital Twin | `/traffic`, `/simulation/*` | Simulation and replay tests | Aggregate fluid model; synthetic traffic |
| F03 Congestion prediction | Complete with limitations | `ml/`, `backend/app/services/prediction.py` | Traffic Forecast, road detail | `/predictions` | `ml/evaluation/results/prediction_results.json`, prediction tests | No real holdout; 181 roads use the fallback model |
| F04 Route planning | Complete and verified | `backend/app/services/routing.py` | Route Planner | `POST /routes` | Route tests, e2e, screenshot `docs/screenshots/desktop/04b-route-planner-result.png` | Synthetic conditions |
| F05 Alternative comparison | Complete and verified | Routing service | Route Planner | `POST /routes/alternatives` | Route tests | Single-route trips reported as such |
| F06 Network impact | Complete with limitations | `backend/app/services/impact.py`, `experiments/phase2b/impact.py` | Network Impact Lab | `/impact/pairs`, `/impact/diversions` | 70 recorded pairs; live what-if verified in the browser (−144 veh·h case) | One seed; about a minute per what-if |
| F07 Coordinated distribution | Complete with limitations | `backend/app/intelligence/`, strategies D–F | Route Planner (Cooperative), Digital Twin | `POST /routes` (mode), `/twin/comparisons`, `POST /optimization/plans` | Phase 2B strategy studies | The optimisation-plan endpoint has no page of its own; small seed counts |
| F08 Incident simulation | Complete and verified | `backend/app/services/incidents.py` | Incidents | `/incidents` (create, edit, clear) | Incident tests; create/edit/clear verified live | Incidents are operator inputs to the simulation, not real events |
| F09 Emergency priority | Complete with limitations | `backend/app/services/emergency.py` | Emergency Response | `/emergency/requests`, `/emergency/facilities` | `docs/emergency_intelligence_report.md`; recorded E3 evidence on the page | 386 of 2,000 request origins unreachable; no dispatch integration |
| F10 Peak scenarios | Complete with limitations | Scenario catalog, experiment runner, twin | Digital Twin, Analytics & Research | `/scenarios`, `/twin/*`, `/evaluation/*` | `docs/scenario_capability_matrix.md` | 10 scenarios one-seed only |
| F11 Predictive alerts | Complete with limitations | `backend/app/services/alerts.py` | Command Center, Traffic Forecast | `/alerts` | `ml/evaluation/results/alert_results.json` | Synthetic labels and thresholds |
| F12 Digital twin | Complete and verified | `backend/app/services/twin_compare.py` | Digital Twin | `/twin/comparisons` | Twin tests; live S10 comparison (−336 veh·h, −3.9 %) matches the recorded study | Not a calibrated live twin of Dhaka |
| F13 Fair routing | Complete with limitations | Strategy F, detour cap | Route Planner, Analytics & Research | `POST /routes` | Fairness tests, `q4_pareto.csv` | No socioeconomic or mode equity data |
| F14 What-if analysis | Complete with limitations | Impact jobs, twin comparisons | Network Impact Lab, Digital Twin | `/impact/diversions`, `/twin/comparisons` | Live runs verified in the browser | S11, S14, S16–S18 partial in the twin |
| F15 Demand analytics | Complete with limitations | Analytics and demand services | Analytics & Research | `/demand/*`, `/analytics/*`, CSV exports | Analytics tests | Synthetic OD demand |
| F16 Sensor failure handling | Complete with limitations | State quality flags, prediction guard | Command Center, Traffic Forecast | `/traffic` (quality), `/predictions` (degraded) | Data-quality tests | Synthetic failure patterns |
| F17 Explainable recommendations | Complete with limitations | Route reasons and badges | Route Planner | `POST /routes` (`reason`) | Route tests | Explanations describe model inputs, not causes |
| F18 Prediction confidence | Complete with limitations | Conformal intervals (`ml/evaluation/uncertainty.py`) | Traffic Forecast ("likely range"), road detail | `/predictions` | `uncertainty_results.json` | Calibration under real conditions unknown |
| F19 Emergency signal priority | Experimental only (simulation) | Emergency E3 strategy | Emergency Response | `POST /emergency/requests` (E1–E3 comparison) | Recorded experiment: median −55.5 s for the vehicle and +65.3 veh·h in total for other traffic, over the 42 requests reachable by all three methods (60 simulated) | Simulated signal control; cannot control real signals |
| F20 Research analytics | Complete with limitations | Evaluation and artifact services | Analytics & Research | `/evaluation/*` | e2e; stored results | Stored synthetic results |
| F21 Simulation replay | Complete and verified | Replay clock, WebSocket | Command Center (replay controls, admin) | `/traffic/replay`, `/ws` | Replay and WebSocket tests | 5-minute aggregate states, not vehicle trajectories |
| F22 Mixed vehicle simulation | Deferred | — | — | — | DhaTraX class mix used as context only | Engine is single-class |
| F23 Environmental impact | Deferred | — | — | — | No implementation | Dhaka fleet emission factors unavailable |
| F24 Public transport intelligence | Deferred | — | — | — | No implementation | No open Dhaka GTFS data |

## Demonstration readiness

The full system runs from one command (`python scripts/start_demo.py`) on one machine without internet, once the local V2.1 traffic tables exist. The release Docker image was rebuilt from the final code and verified on 25 December 2026 (image `sha256:9d53b8d4a5af`). The image was healthy, ran as a non-root user, reported all 15 services available, enforced authentication, and passed the full end-to-end suite (desktop and phone) against the container. Not verified: live sensor integration, validation of predictions against real traffic, multi-process throughput, and any public deployment. No public deployment exists.
