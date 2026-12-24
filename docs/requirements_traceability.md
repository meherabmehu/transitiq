# Competition requirements and feature traceability

Status reflects the backend implementation and evidence committed on `main` on 25 December 2026. The final test run passed 440 tests (359 backend, 81 repository; commands in `docs/phase_2b_hardening_completion_report.md` section P). All traffic predictions and operational traffic results use synthetic V2.1 data unless a row explicitly says otherwise. Frontend work remains on hold.

## Core challenges C1–C8

| ID | Requirement | Status and implementation | Evidence and remaining limitation |
|---|---|---|---|
| C1 | Traffic prediction | Implemented with limitations. `ml/`, `backend/app/services/prediction.py` | Chronological evaluation, ablation, jitter, onset, uncertainty artifacts in `ml/evaluation/results/`. Synthetic-only truth; jitter and incident calibration remain limited. |
| C2 | Dynamic routing | Implemented and tested. `backend/app/routing/graph.py`, `backend/app/services/routing.py` | Routing audit and route hardening tests. No independent real-time traffic validation. |
| C3 | Network-level optimization | Implemented with simulation evidence. `backend/app/intelligence/`, `backend/app/services/impact.py` | `experiments/phase2b/results/`, `docs/network_optimization_report.md`. Aggregate fluid engine, synthetic demand. |
| C4 | Demand analysis | Implemented. `backend/app/services/analytics.py` | Analytics API tests and synthetic OD data. |
| C5 | Road restrictions | Implemented and tested. `backend/app/services/routing.py`, incident and simulation domains | Closure and restriction routing tests. Coverage is bounded by mapped network restrictions and synthetic incidents. |
| C6 | Multi-objective optimization | Implemented experimentally and in backend intelligence. `backend/app/intelligence/` | Pareto artifacts and `docs/network_optimization_report.md`. Equity attributes are unavailable. |
| C7 | Data quality | Implemented with limitations. `backend/app/data/context.py`, prediction service and `ml/guard.py` | Missing, stale, delayed, and OOD handling tests. Input patterns are synthetic. |
| C8 | Scalability | Partially verified. `backend/scripts/load_test.py`, routing audit | Local routing timings exist. No production-scale claim or broad capacity benchmark. |

## Technical expectations

| Requirement | Status | Evidence and limitation |
|---|---|---|
| Road network representation | Implemented and tested | Turn-aware directed graph, GeoJSON and routing audit. OSM-derived subnetwork scope. |
| Traffic information management | Implemented | Dataset context, replay state and API tests. Traffic values are synthetic. |
| Congestion prediction | Implemented with limitations | Prediction model service, leakage guard, evaluation artifacts. Not validated against independent Dhaka sensor holdout. |
| Dynamic route optimization | Implemented and tested | Time-dependent routing and reroute behavior. |
| Alternative route comparison | Implemented and tested | Candidate and alternative route service plus routing tests. Some OD pairs have one feasible route. |
| Geospatial visualization | Frontend pending | Backend GeoJSON is available. No frontend work authorized. |
| Analytics dashboard | Frontend pending | Analytics API exists. Dashboard not implemented. |
| Scenario evaluation | Implemented experimentally | Paired runs in `experiments/phase2b/` and paired twin comparisons (`/twin/comparisons`). Per-scenario coverage of S01–S20 is in `docs/scenario_capability_matrix.md`. |

## Judging requirements F1–F10

| ID | Requirement | Status | Evidence and limitation |
|---|---|---|---|
| F1 | Problem understanding | Complete | `plan.md`, research and Dhaka data limitations. |
| F2 | Research | Complete with synthetic-data caveats | `docs/research.md`, `docs/research/final_research_review.md`. |
| F3 | Architecture | Complete | `docs/architecture.md`, backend implementation. |
| F4 | Working implementation | Backend implemented and test verified | 440 tests passed. Frontend remains pending. |
| F5 | Intelligent component | Implemented with limitations | Prediction, coordinated routing and emergency services. Synthetic evaluation only. |
| F6 | Data validation | Complete for committed dataset evidence | Dataset manifests, audits and integrity tests. |
| F7 | Testing | Complete for current automated suite | Full backend and repository pytest suites; counts in `docs/phase_2b_hardening_completion_report.md` section P. Docker image build and data-backed container smoke check passed on 24 Dec 2026 (section O). |
| F8 | Evaluation | Implemented with limitations | Phase 2B paired experiments and scientific report. Several scenarios omitted and seed counts are small. |
| F9 | Security and reliability | Implemented and tested | Auth, roles, rate limits, WebSocket controls, lifecycle and failure-mode tests. |
| F10 | Future scalability | Documented | Single-process limits and future architecture documented. Production scale not measured. |

## Research questions Q1–Q5

| ID | Question | Status | Evidence and limitation |
|---|---|---|---|
| Q1 | Can individually shortest routes worsen network performance? | Answered in simulation: yes | Shortest-length routing (A) is +5.9 % TSTT vs base on S02 (CI [227, 312] veh·h, 0 / 5 seeds better) and +21.4 % vs B at full adoption. Fastest-time routing (B) improves by 4.3 %. `docs/research/research_questions_q1_q5.md`. Synthetic aggregate engine. |
| Q2 | How does the system respond to unusual traffic patterns? | Partially answered | Accident, closure, 1.1–1.2× demand, stale information, forecast-error profiles, jitter and missing data are quantified in `docs/research/research_questions_q1_q5.md`. Rain, waterlogging, surge, evening peak, weekend and multiple incidents have one-seed twin comparisons (F better than canonical in all 10; F worse than B on S03), `experiments/phase2b/hardening/results/scenario_coverage.csv`. |
| Q3 | What happens when multiple users choose the same alternative? | Answered in simulation | Gains flatten above 75 % adoption. Fixed diversions hurt in the typical case: median ΔTSTT goes from +9.6 veh·h at 10 % to +328.7 veh·h at 100 %, and 22 / 70 pairs improve. `docs/research/research_questions_q1_q5.md`, `docs/network_optimization_report.md`. Limited seeds; fluid cohorts. |
| Q4 | Can multi-objective optimization improve distribution while maintaining fairness? | Answered in simulation: flat trade-off | The externality weight and fairness cap move TSTT by ≤ 3.6 veh·h. The predicted detour cap holds; about 1.8 % realised violations. Coordination without prediction (D vs B) is not significant. `q4_pareto.csv`. No equity attributes in the data. |
| Q5 | How do prediction errors affect routing quality? | Answered in simulation | The value of prediction is +55 veh·h at σ = 0 and turns negative at σ = 0.3 (−38.7 veh·h for C). Jitter-type residuals cost +3.3 % TSTT; a conservative fallback recovers it. `q5_prediction_error.csv`, `docs/research/research_questions_q1_q5.md`. Online same-slot predictor, not the served model. |

## Feature traceability F01–F24

| Feature | Status | Source and evidence | Limitation or frontend dependency |
|---|---|---|---|
| F01 Road network | Implemented | `backend/app/routing/graph.py`, routing audit | Backend GeoJSON exists; map UI pending. |
| F02 Traffic simulation | Implemented with limitations | `backend/app/services/simulation.py`, V2.1 engine | Aggregate fluid model, synthetic traffic. |
| F03 Congestion prediction | Implemented with limitations | `backend/app/services/prediction.py`, `ml/` | No independent real Dhaka holdout. |
| F04 Route planning | Implemented | `backend/app/services/routing.py` | Synthetic replay conditions. |
| F05 Alternative comparison | Implemented | Routing API and tests | Single-route OD pairs are reported. |
| F06 Network impact | Implemented and evaluated | `backend/app/services/impact.py`, `experiments/phase2b/impact.py` | Synthetic experiment model. |
| F07 Coordinated distribution | Implemented and evaluated | `backend/app/intelligence/`, phase2b strategy studies | Simulation evidence, limited seeds. |
| F08 Incident simulation | Implemented | Incident service and simulation tests | Incident distribution is assumed/synthetic. |
| F09 Emergency priority | Implemented with simulated evidence | `backend/app/services/emergency.py`, `docs/emergency_intelligence_report.md` | Signal priority is simulated; no live dispatch integration. |
| F10 Peak scenarios | Implemented and evaluated | Scenario catalog, experiment runner, twin comparisons; `docs/scenario_capability_matrix.md` | All 20 scenarios have evidence; 10 of them from one-seed twin comparisons only. |
| F11 Predictive alerts | Implemented with limitations | Alert evaluation and API | Synthetic labels and thresholds. |
| F12 Digital twin | Implemented and tested | `backend/app/services/twin_compare.py`, twin tests | Synthetic paired engine, not calibrated live twin. |
| F13 Fair routing | Implemented with limitations | Intelligence assignment and fairness tests | No socioeconomic or mode equity dataset. |
| F14 What-if analysis | Implemented with limitations | Scenario and simulation services, `/twin/comparisons`, `/impact/diversions` | S11, S14 and S16–S18 are partial in the twin (gaps listed in the capability matrix). |
| F15 Demand analytics | Implemented | Analytics service and tests | Synthetic OD demand. |
| F16 Sensor failure handling | Implemented and tested | Observation context and prediction flags | Synthetic failure and delay patterns. |
| F17 Explainable recommendations | Implemented with limitations | Routing explanations in service | Explanations derive from model inputs, not causal evidence. |
| F18 Prediction confidence | Implemented with limitations | `ml/evaluation/uncertainty.py`, prediction API | Calibration under unseen real conditions unresolved. |
| F19 Emergency signal priority | Implemented in simulation | Emergency service and priority experiment | Simulated signal control only. |
| F20 Research analytics | Backend implemented | Analytics API and experiment artifacts | Dashboard frontend pending. |
| F21 Simulation replay | Implemented and tested | Replay and simulation services | Five-minute aggregate states, not vehicle trajectories. |
| F22 Mixed vehicle simulation | Deferred | DhaTraX class mix used as context | Engine remains aggregate single-class. |
| F23 Environmental impact | Deferred | No implementation evidence | Dhaka fleet emission factors unavailable. |
| F24 Public transport intelligence | Deferred | No implementation evidence | Open Dhaka GTFS/route inputs unavailable. |

## Demonstration readiness

Backend APIs and synthetic-data workflows are suitable for a controlled demonstration. The Docker image build and data-backed smoke verification passed on 24 Dec 2026, before the final commits; they were not re-run on the final commit. Frontend pages, live sensor integration, real-world prediction validation, and production-scale throughput remain outside verified readiness. Reproduction commands and experiment limitations are recorded in `experiments/phase2b/README.md` and `docs/research/phase2b_scientific_evaluation.md`.
