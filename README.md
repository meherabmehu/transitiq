# TransitIQ

**Predictive Urban Mobility Intelligence and Dynamic Traffic Optimization System.** Our entry to YSSE Innovation 1.0 (Inter-Wing Hackathon 2026), Problem 05 Smart Mobility, with Dhaka, Bangladesh as the study area.

> **Current status: Phase 1 of 9 is complete (research, data foundation, validation, documentation).** The API, routing coordinator, prediction model, frontend and experiments are designed but **not implemented yet**. All traffic data in this repository is **synthetic**; the road network is real OpenStreetMap data.

## Problem

Navigation apps optimise each trip on its own. When many drivers get the same "best" alternative, the congestion moves instead of going away. Problem 05 asks for prediction, dynamic routing and network-level optimisation that handle road restrictions, multiple objectives, poor data quality and scale.

**Research question:** can coordinated predictive route recommendations reduce total network travel time while limiting the extra travel time for each traveller?

## Proposed solution

* Short-term speed and congestion forecasts (5/15/30 min) per road segment (XGBoost, compared with persistence and historical-average baselines).
* Coordinated routing: marginal-cost incremental assignment over diverse alternatives, using predicted background traffic and the routes already recommended, so load spreads instead of piling onto one detour.
* A hard fairness cap: no traveller's recommended ETA exceeds (1 + ε) x their fastest option.
* A digital twin that compares conventional and coordinated routing under identical demand, incidents and seeds, measured in an independent dynamic queue simulator.

Details: [plan.md](plan.md) (master plan), [docs/algorithms.md](docs/algorithms.md), [docs/architecture.md](docs/architecture.md).

## What exists now (Phase 1)

| Component | State |
|---|---|
| Dhaka road network from OSM (6,267 nodes, 14,981 directed edges, 1,163.5 km) with estimated lanes, speeds and capacities | Implemented |
| Simulation subnetwork: 517 arterial edges, 53.97 km, strongly connected | Implemented |
| Synthetic traffic: 30 days x 5 min x 517 edges = 4,466,880 rows, from a calibrated spatial-queue model (seed 42) | Implemented |
| Demand zones, OD demand, incidents, weather, observation noise and gaps | Implemented |
| 12 scenarios (rush hours, accident, closure, rain, surge, missing/delayed data, prediction error, partial adoption, emergency) | Defined; S01-S08 smoke-tested |
| Leakage-safe ML features and chronological 21/4/5-day split | Implemented |
| Validation (49 checks) and tests (18) | All pass |
| Backend, routing coordinator, ML models, frontend, experiments | Planned (Phases 2-9) |

## Architecture overview

A modular monolith: a FastAPI backend (network, traffic state, prediction, routing, simulation and analytics services) and a React + MapLibre frontend over REST and WebSocket. The Phase 1 data pipeline feeds both. Diagrams: [docs/architecture.md](docs/architecture.md).

## Technology stack

Python 3.12, OSMnx, NetworkX, GeoPandas, Shapely, pyproj, pandas, NumPy, SciPy, PyArrow, scikit-learn, XGBoost, pytest (pinned in [requirements.txt](requirements.txt)). Planned: FastAPI, Pydantic, React, TypeScript, Vite, Tailwind CSS, MapLibre GL JS, Recharts, SQLite, Locust.

## Repository structure

```text
config/        pipeline parameters (data_pipeline.yaml)
scripts/       download, preprocessing, generation, validation, prepare_data.py
datasets/      raw, processed, synthetic, samples, validation (see datasets/README.md)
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
python scripts/prepare_data.py --seed 42            # full Phase 1 pipeline (downloads are cached)
python scripts/prepare_data.py --seed 42 --offline  # use the raw files already in datasets/raw
python scripts/prepare_data.py --validate-only      # re-run validation only
```

Options: `--days`, `--interval-minutes`, `--road-count`, `--output-dir`, `--calibrate`, `--skip-smoke-runs`, `--force`. Three large derived files (`historical_traffic`, `traffic_features`, `traffic_targets` parquet) are not in Git. The command above rebuilds them, and their SHA-256 checksums are in [datasets/validation/dataset_manifest.json](datasets/validation/dataset_manifest.json). Individual stages can be run on their own (see the script docstrings in `scripts/`).

## Testing

```bash
python -m pytest -q                                   # 18 tests
python scripts/validation/validate_datasets.py        # 49 dataset checks -> datasets/validation/quality_report.md
```

## Dataset sources

* **OpenStreetMap** road network and POIs via the Overpass API (OSMnx). Real data.
* **DhaTraX** (Zenodo, doi:10.5281/zenodo.22157752). Real Dhaka 5-min traffic aggregates, used only to calibrate the demand level.
* **Synthetic** traffic, demand, incidents and weather generated by this repository.

See [docs/dataset_sources.md](docs/dataset_sources.md) and [docs/data_dictionary.md](docs/data_dictionary.md).

## Licensing and attribution

* Map data © OpenStreetMap contributors, Open Database License (ODbL 1.0), https://www.openstreetmap.org/copyright. Processed road files are a derived database under ODbL.
* DhaTraX by A. Protim Roy and A. Enam (2026), CC BY 4.0.
* Third-party library licences and the AI-assistance disclosure are in [docs/competition_compliance.md](docs/competition_compliance.md).

## Known limitations

* Synthetic congestion is milder than real Dhaka traffic: median weekday morning speeds are about 34 km/h in the simulation, against a DhaTraX daytime median of 11.4 km/h.
* Lanes (22 % of simulation edges), free-flow speeds and capacities are estimated from road class.
* Turn restrictions, signals, mixed-vehicle effects and non-motorised traffic are not modelled.
* Forecasting and routing results, once produced, will be valid for the simulated environment only.

Full list: [docs/assumptions.md](docs/assumptions.md) and [plan.md §55](plan.md).

## Documentation

[plan.md](plan.md) · [research](docs/research.md) · [architecture](docs/architecture.md) · [algorithms](docs/algorithms.md) · [evaluation design](docs/evaluation.md) · [API specification](docs/api_specification.md) · [requirements traceability](docs/requirements_traceability.md) · [dataset sources](docs/dataset_sources.md) · [data dictionary](docs/data_dictionary.md) · [assumptions](docs/assumptions.md) · [competition compliance](docs/competition_compliance.md) · [development roadmap](docs/development_roadmap.md) · [quality report](datasets/validation/quality_report.md)
