# TransitIQ

**Predictive Urban Mobility Intelligence and Dynamic Traffic Optimization System.** Our entry to YSSE Innovation 1.0 (Inter-Wing Hackathon 2026), Problem 05 Smart Mobility, with Dhaka, Bangladesh as the study area.

> **Status (25 December 2026): complete prototype.** The data foundation (Phases 1–1.6), the backend (Phases 2A and 2B) and the eight-page web application (Phases 3–4) are implemented, tested and integrated. It runs from one command or as a Docker image. **There is no public deployment.** All traffic data in this repository is **synthetic**. The road network, facilities, restrictions and signal tags are real OpenStreetMap data; DhaTraX is the only real traffic measurement, used for calibration. Final status and evidence: [docs/final_project_completion_report.md](docs/final_project_completion_report.md).

![Command Center](docs/screenshots/desktop/01-command-center.png)

## Quick start

```bash
python -m venv .venv && .venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt -r backend/requirements.txt
python scripts/prepare_data.py --version v2.1 --seed 42  # once: rebuilds the local-only traffic tables (~50 min)
python scripts/start_demo.py --build                     # builds the web app (needs Node.js), then serves http://127.0.0.1:8900
```

Read-only pages need no sign-in. Operator tokens for the demonstration are created in `backend/var/demo_tokens.txt` (git-ignored). Guides: [user and operator guide](docs/user_guide.md) · [deployment guide](docs/deployment_guide.md) (includes Docker) · [offline demonstration guide](docs/offline_demo_guide.md).

## The eight pages

| Page | What it answers |
|---|---|
| Command Center | What is the network like now, and what needs attention? |
| Traffic Forecast | Where will congestion be in 5, 15 or 30 minutes, and how sure is that? |
| Incidents | Record accidents, works and closures; routing and alerts react immediately |
| Route Planner | Compare routes for a trip: fastest, balanced or cooperative (with a 15 % fairness cap) |
| Emergency Response | Which hospitals are reachable fastest by road, and what does signal priority gain and cost? |
| Network Impact Lab | Does diverting traffic around an incident help the whole network? |
| Digital Twin | Today's routing against TransitIQ under identical simulated conditions |
| Analytics & Research | The evidence, research answers, negative results and limits |

Screenshots of every page at desktop, tablet and phone sizes: [docs/screenshots/](docs/screenshots/).

## Problem

Navigation apps optimise each trip on its own. When many drivers get the same "best" alternative, the congestion moves instead of going away. Problem 05 asks for prediction, dynamic routing and network-level optimisation that handle road restrictions, multiple objectives, poor data quality and scale.

**Research question:** can coordinated predictive route recommendations reduce total network travel time while limiting the extra travel time for each traveller?

## Proposed solution

* Short-term speed and congestion forecasts (5/15/30 min) per road segment (XGBoost, compared with persistence and historical-average baselines).
* Coordinated routing: marginal-cost incremental assignment over diverse alternatives, using predicted background traffic and the routes already recommended, so load spreads instead of piling onto one detour.
* A hard fairness cap: no traveller's recommended ETA exceeds (1 + ε) x their fastest option.
* A digital twin that compares conventional and coordinated routing under identical demand, incidents and seeds, measured in an independent dynamic queue simulator.

Details: [plan.md](plan.md) (master plan), [docs/algorithms.md](docs/algorithms.md), [docs/architecture.md](docs/architecture.md).

## What exists

| Component | State |
|---|---|
| Dhaka road network from OSM (6,267 nodes, 14,981 directed edges, 1,163.5 km) with estimated lanes, speeds and capacities | Implemented |
| Simulation subnetwork: 517 arterial edges, 53.97 km, strongly connected | Implemented |
| Synthetic traffic **V1** (Phase 1) and **V2** (Phase 1.5): 30 days × 5 min × 517 edges, kept unchanged and reproducible | Implemented |
| Synthetic traffic **V2.1** (Phase 1.6, **recommended**): V2 engine plus time-of-day signal plans; 4,466,880 rows; 47/47 validation checks | Implemented |
| Supplementary real data (OSM, Open-Meteo): 250 hospitals, 95 emergency facilities, 499 road rules and 25 turn restrictions, 79 signal nodes, hourly weather | Implemented |
| Derived network data: adjacency, dependencies, criticality, 1,931 alternative routes, OD connectivity, bottlenecks, junction movements, signal approaches, hospital access | Implemented |
| Congestion events (2,909) and alert targets | Implemented |
| Scenario data: catalog S01-S20, 150-incident library, 2,000 emergency requests, diversion, adoption, signal-plan, sensor-failure, weather and event profiles; two data pilots | Implemented (data only) |
| Operational and simulator feature manifests, leakage report, frozen baselines | Implemented |
| Dataset registry and complete manifest with checksums | Implemented |
| Backend API (`backend/`): network, traffic replay, prediction, alerts, routing A–F, emergency E1–E3, incidents, digital twin and paired comparisons, network impact, analytics, WebSocket | Implemented (Phases 2A/2B); see [backend/README.md](backend/README.md) |
| Congestion prediction models (`ml/`, `models/`): XGBoost 5/15/30 min, onset classifier, conformal intervals, leakage and integrity guards | Implemented; synthetic evaluation only |
| Paired experiments (`experiments/phase2b/`): strategies A–F, adoption, prediction error, fairness, 70 diversion pairs, emergency E1–E3 | Implemented; results in `experiments/phase2b/results/` |
| Web application (`frontend/`): 8 pages, MapLibre map with an offline street layer, operator sign-in, live updates | Implemented (Phases 3–4); see [frontend/README.md](frontend/README.md) |

## Architecture overview

A modular monolith: a FastAPI backend (network, traffic state, prediction, routing, simulation and analytics services) and a React + MapLibre frontend over REST and WebSocket. The Phase 1 data pipeline feeds both. Diagrams: [docs/architecture.md](docs/architecture.md).

## Technology stack

**Data and models:** Python 3.12, OSMnx, NetworkX, GeoPandas, Shapely, pyproj, pandas, NumPy, SciPy, PyArrow, scikit-learn, XGBoost (pinned in [requirements.txt](requirements.txt)). **Backend:** FastAPI, Pydantic, SQLAlchemy + Alembic (SQLite), uvicorn ([backend/requirements.txt](backend/requirements.txt)). **Frontend:** React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query, React Router, MapLibre GL JS, Recharts ([frontend/package.json](frontend/package.json)). **Testing:** pytest, Vitest, Testing Library, Playwright.

## Repository structure

```text
config/        pipeline parameters (data_pipeline.yaml = V1; data_pipeline_v2.yaml and data_pipeline_v2_1.yaml = overrides)
scripts/       download, preprocessing, generation, validation, diagnostics; entry points prepare_data.py,
               prepare_supplementary_data.py, prepare_scenarios.py, validate_datasets.py, prepare_phase_1_6.py
datasets/      raw, processed, synthetic (V1; V2 in synthetic/v2; V2.1 in synthetic/v2_1), supplementary, derived, scenarios,
               samples, validation, calibration, manifests, dataset_registry.json (see datasets/README.md)
simulation/    Phase 1 scenario definitions
backend/       FastAPI service (API, routing, prediction, twin, impact, incidents, WebSocket) and its tests
ml/ models/    congestion prediction training, evaluation and frozen model artifacts
frontend/      React web application (8 pages), unit and end-to-end tests
experiments/   Phase 2B paired experiments and hardening studies with stored results
docs/          research, architecture, algorithms, evaluation, API, audits, ML readiness, handoff
tests/         pytest suite
```

## Installation

Requires Python 3.12 (tested with 3.12.10). No system GIS libraries are needed beyond the pip wheels.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt          # or requirements-lock.txt for the exact reference environment
```

## Dataset preparation and reproduction

Phase 1.6, everything in order (PowerShell or bash, from the repository root):

```bash
python scripts/prepare_phase_1_6.py --seed 42 --offline           # supplementary -> V2.1 -> derived -> scenarios -> ML readiness -> comparison -> registry -> validation
python scripts/prepare_phase_1_6.py --resume                       # skip stages whose outputs exist
python scripts/prepare_phase_1_6.py --validate-only                # validation and tests only
```

Individual stages:

```bash
python scripts/prepare_data.py --version v2.1 --seed 42            # V2.1 traffic, features, manifest, validation (about 45-55 min)
python scripts/prepare_supplementary_data.py --skip-download       # OSM facilities, restrictions, signals, weather (cached), derived network, congestion events
python scripts/prepare_scenarios.py --seed 42                      # scenario data and the two pilots (--quick: no pilots)
python scripts/validate_datasets.py --version v2.1                 # dataset checks + regression tests
python scripts/prepare_data.py --version v2 --seed 42              # V2 (Phase 1.5)
python scripts/prepare_data.py --version v1 --seed 42              # V1 (default; Phase 1)
python scripts/diagnostics/record_v1_baseline.py --check           # confirm the V1 files still match their recorded checksums
```

Large tables (`historical_traffic`, `traffic_features`, `traffic_targets` per version, and any derived file over 10 MB) are not in Git; the commands above rebuild them, and their SHA-256 values are in `datasets/manifests/complete_dataset_manifest.json`. Runtimes and environment: [docs/reproducibility.md](docs/reproducibility.md).

## Testing

```bash
python -m pytest -q tests                             # repository data and integrity tests
cd backend && ../.venv/Scripts/python.exe -m pytest -q   # backend suite (API, routing, prediction, twin, experiments core)
python scripts/validate_datasets.py --version v2.1    # V2.1: 47 checks -> datasets/validation/v2_1/quality_report.md
python scripts/validate_datasets.py --version v2      # V2: 47 checks
python scripts/validate_datasets.py --version v1      # V1: 49 checks
cd frontend && npm run lint && npm test && npm run build   # frontend lint, unit tests, production build
E2E_BROWSER_CHANNEL=msedge npm run e2e                # end-to-end (needs the running app; see frontend/README.md)
```

## Dataset sources

* **OpenStreetMap** road network and POIs via the Overpass API (OSMnx). Real data.
* **DhaTraX** (Zenodo, doi:10.5281/zenodo.22157752). Real Dhaka 5-min traffic aggregates from 3 signalized approaches, used only as a calibration reference. They are not ground truth for the simulated roads.
* **OpenStreetMap** hospitals, emergency facilities, restrictions and signal nodes (Phase 1.6). Real, volunteer-mapped data.
* **Open-Meteo** hourly Dhaka weather (CC BY 4.0), used only for scenario rain profiles.
* **Synthetic** traffic, demand, incidents, emergency requests and scenarios generated by this repository.

See [docs/dataset_sources.md](docs/dataset_sources.md) and [docs/data_dictionary.md](docs/data_dictionary.md).

## Licensing and attribution

* Map data © OpenStreetMap contributors, Open Database License (ODbL 1.0), https://www.openstreetmap.org/copyright. Processed road files are a derived database under ODbL.
* DhaTraX by A. Protim Roy and A. Enam (2026), CC BY 4.0.
* Weather data by Open-Meteo.com, CC BY 4.0.
* Third-party library licences and the AI-assistance disclosure are in [docs/competition_compliance.md](docs/competition_compliance.md).

## Known limitations

* **Observed data.** The only observed traffic data are DhaTraX's 3 approaches, each on one day. There is no independent holdout.
* **Speed.** V2.1 matches the observed approach speed (median 7.5 km/h simulated against 5.95 km/h observed).
* **Flow.** Comparable approaches carry about 15 % of the observed flow, because the synthetic demand routes little traffic through them.
* **Time of day.** V2.1 night signal plans make controlled approaches twice as fast at night as at the peak, but the plans are assumptions, and daytime peaks remain weak.
* **Estimated attributes.** Lanes (22 % of simulation edges), free-flow speeds, capacities, 51 of 73 controlled approaches and all signal timings are estimated.
* **Mixed traffic.** It is represented by an average vehicle. OSM turn restrictions are sparse.
* **Scope of results.** Forecasting, routing, optimisation and emergency results are valid for the simulated environment only. See the Phase 2B reports for model-specific limits (signal-jitter robustness, ETA bias, scenario coverage).
* **Scalability.** One server process. On the development laptop, throughput peaks at 16.3 requests/s with 50 clients and falls to 8.4 with 100 ([performance investigation](backend/docs/performance_investigation.md)). Capacity at scale is not demonstrated.
* **Simulated control.** Emergency signal priority is simulated; TransitIQ does not control real signals.

Full list: [docs/dataset_limitations.md](docs/dataset_limitations.md), [docs/dataset_v1_v2_v2_1_comparison.md](docs/dataset_v1_v2_v2_1_comparison.md) and [plan.md §22](plan.md).

## Documentation

Final: [completion report](docs/final_project_completion_report.md) · [requirements traceability](docs/requirements_traceability.md) · [user guide](docs/user_guide.md) · [deployment](docs/deployment_guide.md) · [offline demo](docs/offline_demo_guide.md) · [performance investigation](backend/docs/performance_investigation.md) · [presentation and judge materials](delivery/)

[plan.md](plan.md) · [research](docs/research.md) · [architecture](docs/architecture.md) · [algorithms](docs/algorithms.md) · [evaluation design](docs/evaluation.md) · [API specification](docs/api_specification.md) · [requirements traceability](docs/requirements_traceability.md) · [dataset sources](docs/dataset_sources.md) · [data dictionary](docs/data_dictionary.md) · [assumptions](docs/assumptions.md) · [competition compliance](docs/competition_compliance.md) · [development roadmap](docs/development_roadmap.md) · [quality report V1](datasets/validation/quality_report.md) · [quality report V2](datasets/validation/v2/quality_report.md)

Phase 1.5: [plan](docs/phase_1_5_plan.md) · [completion report](docs/phase_1_5_completion_report.md) · [V1 vs V2](docs/dataset_v1_vs_v2.md) · [calibration](docs/calibration_report.md) · [methodology](docs/dataset_methodology.md) · [limitations](docs/dataset_limitations.md) · [reproducibility](docs/reproducibility.md) · audits: [V1 dataset](docs/audits/phase1_dataset_audit.md), [road network](docs/audits/road_network_audit.md), [DhaTraX](docs/audits/dhatrax_verification.md), [gridlock](docs/audits/gridlock_root_cause.md), [feature leakage](docs/audits/feature_leakage_audit.md) · [calibration sources](docs/research/traffic_calibration_sources.md)

Phase 2B: [completion report](docs/phase_2b_completion_report.md) · [hardening report](docs/phase_2b_hardening_completion_report.md) · [research questions Q1–Q5](docs/research/research_questions_q1_q5.md) · [scientific evaluation](docs/research/phase2b_scientific_evaluation.md) · [network optimisation](docs/network_optimization_report.md) · [routing engine](docs/routing_engine_report.md) · [emergency intelligence](docs/emergency_intelligence_report.md) · [scenario capability matrix](docs/scenario_capability_matrix.md) · [performance](docs/phase2b_performance_report.md) · [frontend integration](docs/frontend_integration/README.md) · [real-time data availability](docs/research/real_time_traffic_data_availability.md) · [backend](backend/README.md)

Phase 1.6: [plan](docs/phase_1_6_plan.md) · [completion report](docs/phase_1_6_completion_report.md) · [Phase 2 readiness](docs/phase_2_readiness.md) · [Phase 2 handoff](docs/phase_2_handoff.md) · [V1/V2/V2.1 comparison](docs/dataset_v1_v2_v2_1_comparison.md) · [final calibration](docs/final_calibration_report.md) · [dataset inventory](docs/final_dataset_inventory.md) · [scenario catalog](docs/scenario_catalog.md) · [feature matrix](docs/feature_dataset_matrix.md) · [frontend plan](docs/frontend_product_plan.md) · [research review](docs/research/final_research_review.md) · [DhaTraX provenance](docs/research/dhatrax_provenance.md) · audits: [trip accounting](docs/audits/trip_accounting_reconciliation.md), [measurement](docs/audits/traffic_measurement_verification.md), [flow](docs/audits/traffic_flow_audit.md), [temporal variation](docs/audits/temporal_variation_audit.md), [final data quality](docs/audits/final_data_quality_audit.md) · ML: [feature inventory](docs/ml/feature_inventory.md), [readiness](docs/ml/ml_dataset_readiness.md)
