# TransitIQ

**Predictive Urban Mobility Intelligence and Dynamic Traffic Optimization System.** Our entry to YSSE Innovation 1.0 (Inter-Wing Hackathon 2026), Problem 05 Smart Mobility, with Dhaka, Bangladesh as the study area.

> **Current status: Phase 1 (research, data foundation) and Phase 1.5 (dataset audit and calibrated V2 dataset) are complete.** The API, routing coordinator, prediction model, frontend and experiments are designed but **not implemented yet**. All traffic data in this repository is **synthetic**. The road network is real OpenStreetMap data.

## Problem

Navigation apps optimise each trip on its own. When many drivers get the same "best" alternative, the congestion moves instead of going away. Problem 05 asks for prediction, dynamic routing and network-level optimisation that handle road restrictions, multiple objectives, poor data quality and scale.

**Research question:** can coordinated predictive route recommendations reduce total network travel time while limiting the extra travel time for each traveller?

## Proposed solution

* Short-term speed and congestion forecasts (5/15/30 min) per road segment (XGBoost, compared with persistence and historical-average baselines).
* Coordinated routing: marginal-cost incremental assignment over diverse alternatives, using predicted background traffic and the routes already recommended, so load spreads instead of piling onto one detour.
* A hard fairness cap: no traveller's recommended ETA exceeds (1 + ε) x their fastest option.
* A digital twin that compares conventional and coordinated routing under identical demand, incidents and seeds, measured in an independent dynamic queue simulator.

Details: [plan.md](plan.md) (master plan), [docs/algorithms.md](docs/algorithms.md), [docs/architecture.md](docs/architecture.md).

## What exists now (Phases 1 and 1.5)

| Component | State |
|---|---|
| Dhaka road network from OSM (6,267 nodes, 14,981 directed edges, 1,163.5 km) with estimated lanes, speeds and capacities | Implemented |
| Simulation subnetwork: 517 arterial edges, 53.97 km, strongly connected | Implemented |
| Synthetic traffic **V1** (Phase 1): 30 days x 5 min x 517 edges = 4,466,880 rows x 37 (seed 42). Kept unchanged and reproducible | Implemented |
| Synthetic traffic **V2** (Phase 1.5, recommended): same grid, 49 columns. Engine with no vehicle deletion, junction connectors and fixed-time signals, calibrated against DhaTraX approach speeds | Implemented |
| Phase 1.5 audits: V1 structure and statistics, road network, DhaTraX, feature leakage, gridlock root cause, V1 vs V2 comparison | Implemented |
| Demand zones, OD demand, incidents, weather, observation noise and gaps | Implemented |
| 12 scenarios (rush hours, accident, closure, rain, surge, missing/delayed data, prediction error, partial adoption, emergency) | Defined; S01-S08 smoke-tested |
| Leakage-safe ML features and chronological 21/4/5-day split (V1: 29 features and 5 targets; V2: 32 features and 7 targets) | Implemented |
| Validation (V1: 49 checks; V2: 47 checks) and tests (41) | All pass |
| Backend, routing coordinator, ML models, frontend, experiments | Planned (Phases 2-9) |

## Architecture overview

A modular monolith: a FastAPI backend (network, traffic state, prediction, routing, simulation and analytics services) and a React + MapLibre frontend over REST and WebSocket. The Phase 1 data pipeline feeds both. Diagrams: [docs/architecture.md](docs/architecture.md).

## Technology stack

Python 3.12, OSMnx, NetworkX, GeoPandas, Shapely, pyproj, pandas, NumPy, SciPy, PyArrow, scikit-learn, XGBoost, pytest (pinned in [requirements.txt](requirements.txt)). Planned: FastAPI, Pydantic, React, TypeScript, Vite, Tailwind CSS, MapLibre GL JS, Recharts, SQLite, Locust.

## Repository structure

```text
config/        pipeline parameters (data_pipeline.yaml = V1, data_pipeline_v2.yaml = V2 overrides)
scripts/       download, preprocessing, generation, validation, diagnostics (Phase 1.5 audits), prepare_data.py
datasets/      raw, processed, synthetic (V1; V2 in synthetic/v2), samples, validation, calibration, manifests (see datasets/README.md)
simulation/    scenario definitions S01-S12 (engine in Phase 3)
backend/ ml/ frontend/ experiments/ notebooks/   placeholders for later phases
docs/          research, architecture, algorithms, evaluation, API, data docs
tests/         pytest suite
```

## Installation

Requires Python 3.12 (tested with 3.12.10). No system GIS libraries are needed beyond the pip wheels.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## Dataset preparation and reproduction

```bash
python scripts/prepare_data.py --version v2 --seed 42             # V2 dataset (recommended), written to datasets/synthetic/v2
python scripts/prepare_data.py --version v1 --seed 42             # V1 dataset (default; the Phase 1 pipeline, downloads are cached)
python scripts/prepare_data.py --version v1 --seed 42 --offline   # V1 using the raw files already in datasets/raw
python scripts/prepare_data.py --version v2 --validate-only       # re-run the V2 validation only (v1 likewise)
python scripts/diagnostics/record_v1_baseline.py --check          # confirm the V1 files still match their recorded checksums
python scripts/diagnostics/compare_versions.py                    # V1 vs V2 metrics and charts
```

V2 needs the processed road network from the V1 pipeline (`datasets/processed/`), which is in Git.

Options: `--days`, `--interval-minutes`, `--road-count`, `--output-dir`, `--calibrate`, `--skip-smoke-runs`, `--force`. V2 uses `--days`, `--interval-minutes`, `--calibrate` and `--force`. Stages whose outputs already exist are skipped unless `--force` is given. For each version, three large derived files (`historical_traffic`, `traffic_features`, `traffic_targets` parquet) are not in Git. The commands above rebuild them. Their SHA-256 checksums are in [datasets/validation/dataset_manifest.json](datasets/validation/dataset_manifest.json) (V1) and [datasets/synthetic/v2/dataset_manifest.json](datasets/synthetic/v2/dataset_manifest.json) (V2). Runtimes and environment: [docs/reproducibility.md](docs/reproducibility.md). Individual stages can be run on their own (see the script docstrings in `scripts/`).

## Testing

```bash
python -m pytest -q                                   # 41 tests (results: datasets/validation/v2/test_results.txt)
python scripts/validation/validate_datasets.py        # V1: 49 dataset checks -> datasets/validation/quality_report.md
python scripts/validation/validate_v2.py              # V2: 47 dataset checks -> datasets/validation/v2/quality_report.md
```

## Dataset sources

* **OpenStreetMap** road network and POIs via the Overpass API (OSMnx). Real data.
* **DhaTraX** (Zenodo, doi:10.5281/zenodo.22157752). Real Dhaka 5-min traffic aggregates from 3 signalized approaches, used only as a calibration reference. They are not ground truth for the simulated roads.
* **Synthetic** traffic, demand, incidents and weather generated by this repository.

See [docs/dataset_sources.md](docs/dataset_sources.md) and [docs/data_dictionary.md](docs/data_dictionary.md).

## Licensing and attribution

* Map data © OpenStreetMap contributors, Open Database License (ODbL 1.0), https://www.openstreetmap.org/copyright. Processed road files are a derived database under ODbL.
* DhaTraX by A. Protim Roy and A. Enam (2026), CC BY 4.0.
* Third-party library licences and the AI-assistance disclosure are in [docs/competition_compliance.md](docs/competition_compliance.md).

## Known limitations

* **Observed data.** The only observed traffic data are DhaTraX's 3 approaches on 3 days.
* **Speed.** V2 matches the observed approach speed: median 7.5 km/h simulated vs 5.95 km/h observed (V1: 35.5 km/h).
* **Flow.** V2 approach flows are about 15 % of the observed level.
* **Time of day.** Signalized approaches in V2 are equally slow at night and at the peaks, because fixed-time signal delay dominates.
* **Estimated attributes.** Lanes (22 % of simulation edges), free-flow speeds, capacities, 51 of 73 signal locations and all signal timings are estimated.
* **Mixed traffic.** It is represented by an average vehicle. Turn restrictions are not modelled.
* **Scope of results.** Forecasting and routing results, once produced, will be valid for the simulated environment only.

Full list: [docs/dataset_limitations.md](docs/dataset_limitations.md), [docs/dataset_v1_vs_v2.md](docs/dataset_v1_vs_v2.md) and [plan.md §63](plan.md).

## Documentation

[plan.md](plan.md) · [research](docs/research.md) · [architecture](docs/architecture.md) · [algorithms](docs/algorithms.md) · [evaluation design](docs/evaluation.md) · [API specification](docs/api_specification.md) · [requirements traceability](docs/requirements_traceability.md) · [dataset sources](docs/dataset_sources.md) · [data dictionary](docs/data_dictionary.md) · [assumptions](docs/assumptions.md) · [competition compliance](docs/competition_compliance.md) · [development roadmap](docs/development_roadmap.md) · [quality report V1](datasets/validation/quality_report.md) · [quality report V2](datasets/validation/v2/quality_report.md)

Phase 1.5: [plan](docs/phase_1_5_plan.md) · [completion report](docs/phase_1_5_completion_report.md) · [V1 vs V2](docs/dataset_v1_vs_v2.md) · [calibration](docs/calibration_report.md) · [methodology](docs/dataset_methodology.md) · [limitations](docs/dataset_limitations.md) · [reproducibility](docs/reproducibility.md) · audits: [V1 dataset](docs/audits/phase1_dataset_audit.md), [road network](docs/audits/road_network_audit.md), [DhaTraX](docs/audits/dhatrax_verification.md), [gridlock](docs/audits/gridlock_root_cause.md), [feature leakage](docs/audits/feature_leakage_audit.md) · [calibration sources](docs/research/traffic_calibration_sources.md)
