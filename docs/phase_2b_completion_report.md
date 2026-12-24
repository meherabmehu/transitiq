# Phase 2B completion report

Status: **conditional backend completion** as of 25 December 2026. Frontend development remains on hold. All traffic observations and experimental outcomes use synthetic V2.1 data unless stated otherwise.

## A. Executive summary

The backend Phase 2B work is implemented and committed to `main`. The final test run on 25 Dec 2026 passed **440 tests with 0 failures** (359 backend, 81 repository). The Docker image builds, starts with the local V2.1 dataset mounted, passes checksum validation and database migrations, reports readiness, and serves network, traffic, prediction and scenario data. The implementation is suitable for a controlled backend demonstration with explicit synthetic-data disclosure.

## B. Scope and prior gaps

Work addressed routing legality, network optimization, prediction leakage and uncertainty, congestion onset, emergency routing and signal priority simulation, digital twin comparison, analytics, incidents, operational data guards, and API reliability. Scientific gaps remain where independent real traffic, broader perturbation seeds, or production workload evidence are unavailable. Details are in `docs/phase_2b_hardening_completion_report.md`.

## C. Backend workstreams

| Workstream | Completion and evidence |
|---|---|
| Prediction and robustness | `ml/` training/evaluation and backend prediction service. Leakage checks, onset metrics, jitter studies, residual and uncertainty artifacts are in `ml/evaluation/results/`. Synthetic-only validation. |
| Routing and coordination | Turn-aware graph, route service, assignment intelligence and fairness caps in `backend/app/`. Routing audit and hardening tests pass. |
| Network impact and digital twin | Diversion impact and paired twin services. `experiments/phase2b/results/` and `docs/network_optimization_report.md` contain results. |
| Emergency | E1/E2 routing and E3 simulated signal priority. Sixty active-engine request rows are documented in `docs/emergency_intelligence_report.md`. |
| Data integrity | Dataset manifest/checksum verification and canonical integrity tests pass. |
| Security and reliability | Auth, role enforcement, rate limiting, WebSocket lifecycle, background jobs and failure paths are covered by the backend suite. |
| Docker | Image and data-backed container checks passed, details in section O. |
| Frontend | Pending explicit authorization. |

## D. Prediction model

The served prediction path loads the validation-selected XGBoost artifacts and checks the operational feature manifest. Baselines, chronological split artifacts and ablations are stored under `ml/evaluation/results/` and `models/prediction/`. The prior canonical reported MAE values were 0.793, 0.811 and 0.821 km/h at 5, 15 and 30 minutes, compared with the 0.858 same-slot baseline. These values remain synthetic results. No claim of Dhaka predictive accuracy is made.

## E. Signal aliasing and robustness

Signal jitter robustness work uses separate experimental dataset namespaces, seed scripts and manifests. The previously measured 5-minute MAE increase from 0.793 to 1.352 and 90% interval coverage drop from 90.4% to 74.6% remain the baseline warning. Robustness is improved through augmentation and re-evaluation, but broad independent condition generalization is unresolved. V1, V2 and canonical V2.1 remain unchanged.

## F. Congestion onset

Onset and alert studies are in `ml/evaluation/classification_onset.py`, `ml/evaluation/alerts_eval.py` and result artifacts. The earlier non-congested subset F1 values were 0.661 for a dedicated classifier, 0.302 for thresholded regression and 0.063 for persistence. The headline F1 is not presented as onset performance. Event-level alert stability and all-condition coverage remain limited by synthetic labels and scenario coverage.

## G. Prediction uncertainty

Residual-based and conformal methods are evaluated in `ml/evaluation/uncertainty.py`, with results in `ml/evaluation/results/uncertainty_results.json`. The API exposes degraded and uncertainty flags. Coverage under unseen real-world conditions cannot be established from the available data. Incident-row interval undercoverage remains documented.

## H. Routing correctness and ETA

`backend/app/routing/graph.py` uses legal edge transitions, retains parallel roads, and handles restrictions and closure state. `docs/routing_engine_report.md` documents the 517-edge and 367-node graph audit and time-dependent ETA behavior, and `docs/routing_restrictions_audit.md` classifies all 25 OSM turn relations and 80 access rules. Measured against the simulator, the served ETA has −0.2 % bias, 37.6 s MAE and 92.3 % band coverage over 12,000 test trips; it is −2.9 % while queues grow (`backend/docs/results/eta_evaluation.json`). ETA lacks independent real trip-time validation.

## I. Network optimization and diversion

Strategies A–F, adoption sweeps, delayed information, prediction error and stress families are in `experiments/phase2b/results/`. The added q5real study contains 84 variants over three seeds and tests canonical, jitter, incident-aware, 20% missing, 10-minute delay, ±15% bias and spatially correlated residual profiles, with fallback variants. Jitter raised strategy C's mean TSTT from 4,303.4 to 4,445.1 veh·h (3.3%) in the three-seed S06 sample. E with jitter fallback measured 4,269.5 veh·h versus E canonical 4,306.2 veh·h. The diversion study contains 70 pairs. `docs/network_optimization_report.md` describes the assignment model, fairness behavior, conservation checks and sensitivity limitations. All results are synthetic aggregate-fluid simulations.

## J. Multi-objective optimization and fairness

Q4 Pareto results are in `q4_pareto.csv` and `experiments/phase2b/charts/q4_pareto.png`. Fairness is enforced as a predicted detour cap with fallback reporting. No socioeconomic or mode-specific equity data exists, so fairness findings apply only to travel-time detour under the modeled cohorts.

## K. Digital twin and scenarios

Matched paired twin comparisons are implemented in `backend/app/services/twin_compare.py`, registered in the runtime and served at `/twin/comparisons` and `/twin/emergency-probes`. Synchronized frames, time series, deterministic rerun and cancel are covered by 9 tests. The scenario catalog and simulation lifecycle endpoints are available. Per-scenario coverage is in `docs/scenario_capability_matrix.md`, and the comparisons for the scenarios without strategy-matrix evidence are in section K of the hardening report.

## L. Emergency routing and signal priority

E1, E2 and simulated E3 results cover 60 requests in `docs/emergency_intelligence_report.md`. E3 reduced median emergency trip time by 55.5 seconds against E2 among the 42 requests reachable by all three methods, while adding 65.3 vehicle-hours of general-traffic delay across those requests. Results use one synthetic base day and one seed. Priority is simulated, not connected to real signals.

## M. Demand and analytics

Demand and analytics endpoints read V2.1 OD and network tables. Data-backed startup and API smoke checks passed. Demand remains synthetic.

## N. Data integrity and reproducibility

Dataset checksum validation passed during the Docker data-backed startup. Canonical integrity tests passed in the full suite. Experiment protocols, commands, seeds, raw outputs and limitations are in `experiments/phase2b/README.md` and `docs/research/phase2b_scientific_evaluation.md`.

## O. Security, reliability and performance

The automated suite covers auth, roles, WebSockets, lifecycle and failure paths. On 24 Dec 2026, before the final commits (not re-run on the final commit), the Docker build command `docker build -t transitiq-backend:phase2b .` succeeded using CPU-only XGBoost 3.5.0. With V2.1 datasets mounted and `TRANSITIQ_DB_AUTO_MIGRATE=true`, checksum verification passed, migrations reached revision `0002`, readiness returned HTTP 200, and all 14 services reported available. Network metadata, traffic summary, predictions and scenarios returned data. The temporary data-backed container was stopped. A bounded local load run is recorded in `backend/docs/results/phase2b_load_smoke.json`: startup to ready took 10.9 s. Concurrency 1 achieved 12.47 requests/s with P50 36.8 ms and P95 271.4 ms, while concurrency 10 achieved 26.03 requests/s with P50 343.3 ms and P95 809.7 ms. Both 60-request phases had zero timeouts, unexpected statuses, or illegal routes. Route cache cold P50/P95 was 635.7/974.2 ms and warm P50/P95 was 643.6/862.9 ms over 40 requests per pass, so this sample did not show a warm-cache P50 improvement. Ten WebSocket clients received a mean of 3 frames each with 18.7 ms P95 delivery delay. P99 was not reported because each sample was below 100 observations. This short single-machine run is not a production capacity benchmark. A fuller run on 25 Dec 2026 (300 requests per level at concurrency 1/10/50/100, `backend/docs/results/load_test.json`, `docs/phase2b_performance_report.md`) had no timeouts or illegal routes. Throughput peaked at 16.3 req/s at concurrency 50 and fell to 8.4 req/s at 100 with P50 10.9 s, because the single process saturates one CPU core.

## P. Test results

Final run, 25 Dec 2026:

* Backend (from `backend/`): `../.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` gave **359 passed, 0 failures in 212.4 s**.
* Repository (from the root): `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider tests` gave **81 passed, 0 failures**.

Total: 440 passed. The earlier combined run on 24 Dec gave 439 passed with 1 warning (Starlette's deprecation notice for `httpx` in `starlette.testclient`). The final review added one test (twin emergency-probe permissions).

## Q. Competition traceability

The current matrix is `docs/requirements_traceability.md`. It records status for C1–C8, technical expectations, F1–F10, Q1–Q5 and F01–F24, including synthetic-data and frontend limits. Q1–Q5 are answered with numbers in `docs/research/research_questions_q1_q5.md`. Advanced F22–F24 remain deferred.

## R. Git and repository status

Phase 2B is committed on `main`. The commit list is in section R of `docs/phase_2b_hardening_completion_report.md`. The push to `origin/main` happens after the final docs commit and is not recorded in this file.

## Remaining readiness

Recommendation: **CONDITIONAL GO** for a backend demonstration using synthetic labels and controlled local data. Real Dhaka validation, wider unseen-condition robustness, production-scale performance, frontend work and complete external integrations remain future or unavailable evidence. See the hardening report for the gap-by-gap classification.
