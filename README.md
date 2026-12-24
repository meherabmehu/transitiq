# TransitIQ

**Predictive Urban Mobility Intelligence and Dynamic Traffic Optimization System.** Our entry to YSSE Innovation 1.0 (Inter-Wing Hackathon 2026), Problem 05 Smart Mobility, with Dhaka, Bangladesh as the study area.

> **Current status: the data foundation is complete** (Phase 1 research and V1 data, Phase 1.5 audit and V2, Phase 1.6 final dataset engineering with V2.1, supplementary real data, derived network data, scenarios and the Phase 2 handoff). The API, routing coordinator, prediction models, frontend and experiments are designed but **not implemented yet**. All traffic data in this repository is **synthetic**. Road network, facilities, restrictions and signal tags are real OpenStreetMap data; DhaTraX is the only real traffic measurement, used for calibration.

## Problem

Navigation apps optimise each trip on its own. When many drivers get the same "best" alternative, the congestion moves instead of going away. Problem 05 asks for prediction, dynamic routing and network-level optimisation that handle road restrictions, multiple objectives, poor data quality and scale.

**Research question:** can coordinated predictive route recommendations reduce total network travel time while limiting the extra travel time for each traveller?

## Proposed solution

* Short-term speed and congestion forecasts (5/15/30 min) per road segment (XGBoost, compared with persistence and historical-average baselines).
* Coordinated routing: marginal-cost incremental assignment over diverse alternatives, using predicted background traffic and the routes already recommended, so load spreads instead of piling onto one detour.
* A hard fairness cap: no traveller's recommended ETA exceeds (1 + ε) x their fastest option.
* A digital twin that compares conventional and coordinated routing under identical demand, incidents and seeds, measured in an independent dynamic queue simulator.

Details: [plan.md](plan.md) (master plan), [docs/algorithms.md](docs/algorithms.md), [docs/architecture.md](docs/architecture.md).

## What exists now (Phases 1, 1.5 and 1.6)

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
| Backend, routing coordinator, ML models, frontend, experiments | Planned (Phase 2 onwards) |

## Architecture overview

A modular monolith: a FastAPI backend (network, traffic state, prediction, routing, simulation and analytics services) and a React + MapLibre frontend over REST and WebSocket. The Phase 1 data pipeline feeds both. Diagrams: [docs/architecture.md](docs/architecture.md).

## Technology stack

Python 3.12, OSMnx, NetworkX, GeoPandas, Shapely, pyproj, pandas, NumPy, SciPy, PyArrow, scikit-learn, XGBoost, pytest (pinned in [requirements.txt](requirements.txt)). Planned: FastAPI, Pydantic, React, TypeScript, Vite, Tailwind CSS, MapLibre GL JS, Recharts, SQLite, Locust.

## Repository structure

```text
config/        pipeline parameters (data_pipeline.yaml = V1; data_pipeline_v2.yaml and data_pipeline_v2_1.yaml = overrides)
scripts/       download, preprocessing, generation, validation, diagnostics; entry points prepare_data.py,
               prepare_supplementary_data.py, prepare_scenarios.py, validate_datasets.py, prepare_phase_1_6.py
datasets/      raw, processed, synthetic (V1; V2 in synthetic/v2; V2.1 in synthetic/v2_1), supplementary, derived, scenarios,
               samples, validation, calibration, manifests, dataset_registry.json (see datasets/README.md)
simulation/    Phase 1 scenario definitions (engine in Phase 3)
backend/ ml/ frontend/ experiments/ notebooks/   placeholders for later phases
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
python -m pytest -q                                   # 69 tests, all pass on 24 Dec 2026 (results: datasets/validation/v2_1/test_results.txt)
python scripts/validate_datasets.py --version v2.1    # V2.1: 47 checks -> datasets/validation/v2_1/quality_report.md
python scripts/validate_datasets.py --version v2      # V2: 47 checks
python scripts/validate_datasets.py --version v1      # V1: 49 checks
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
* **Scope of results.** Forecasting and routing results, once produced, will be valid for the simulated environment only.

Full list: [docs/dataset_limitations.md](docs/dataset_limitations.md), [docs/dataset_v1_v2_v2_1_comparison.md](docs/dataset_v1_v2_v2_1_comparison.md) and [plan.md §22](plan.md).

## Documentation

[plan.md](plan.md) · [research](docs/research.md) · [architecture](docs/architecture.md) · [algorithms](docs/algorithms.md) · [evaluation design](docs/evaluation.md) · [API specification](docs/api_specification.md) · [requirements traceability](docs/requirements_traceability.md) · [dataset sources](docs/dataset_sources.md) · [data dictionary](docs/data_dictionary.md) · [assumptions](docs/assumptions.md) · [competition compliance](docs/competition_compliance.md) · [development roadmap](docs/development_roadmap.md) · [quality report V1](datasets/validation/quality_report.md) · [quality report V2](datasets/validation/v2/quality_report.md)

Phase 1.5: [plan](docs/phase_1_5_plan.md) · [completion report](docs/phase_1_5_completion_report.md) · [V1 vs V2](docs/dataset_v1_vs_v2.md) · [calibration](docs/calibration_report.md) · [methodology](docs/dataset_methodology.md) · [limitations](docs/dataset_limitations.md) · [reproducibility](docs/reproducibility.md) · audits: [V1 dataset](docs/audits/phase1_dataset_audit.md), [road network](docs/audits/road_network_audit.md), [DhaTraX](docs/audits/dhatrax_verification.md), [gridlock](docs/audits/gridlock_root_cause.md), [feature leakage](docs/audits/feature_leakage_audit.md) · [calibration sources](docs/research/traffic_calibration_sources.md)

Phase 1.6: [plan](docs/phase_1_6_plan.md) · [completion report](docs/phase_1_6_completion_report.md) · [Phase 2 readiness](docs/phase_2_readiness.md) · [Phase 2 handoff](docs/phase_2_handoff.md) · [V1/V2/V2.1 comparison](docs/dataset_v1_v2_v2_1_comparison.md) · [final calibration](docs/final_calibration_report.md) · [dataset inventory](docs/final_dataset_inventory.md) · [scenario catalog](docs/scenario_catalog.md) · [feature matrix](docs/feature_dataset_matrix.md) · [frontend plan](docs/frontend_product_plan.md) · [research review](docs/research/final_research_review.md) · [DhaTraX provenance](docs/research/dhatrax_provenance.md) · audits: [trip accounting](docs/audits/trip_accounting_reconciliation.md), [measurement](docs/audits/traffic_measurement_verification.md), [flow](docs/audits/traffic_flow_audit.md), [temporal variation](docs/audits/temporal_variation_audit.md), [final data quality](docs/audits/final_data_quality_audit.md) · ML: [feature inventory](docs/ml/feature_inventory.md), [readiness](docs/ml/ml_dataset_readiness.md)
