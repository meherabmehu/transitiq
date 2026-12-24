# Phase 1.6 plan: final dataset engineering and Phase 2 readiness

Phase 1.6 covers data, calibration, offline scenario generation, validation and documentation. Backend, frontend,
production routing or optimisation, model training and deployment are out of scope. Phase 2 starts only when explicitly
authorised.

## Baseline (recorded 24 December 2026, 12:16 Asia/Dhaka)

| item | value |
|---|---|
| repository | `E:\transitiq`, remote `origin` = https://github.com/meherabmehu/transitiq.git, branch `main` |
| HEAD | `7b648b4` ("adding the phase 1.5 completion report"), equal to `origin/main` |
| working tree | clean |
| commit identity | meherabmehu (repository-local configuration, unchanged) |
| Git LFS | installed (3.7.1) but not configured for this repository; large tables stay local |
| disk / memory / CPU | 115 GB free on E:, 15.7 GB RAM, 8 logical processors |
| V1 | `datasets/synthetic/` (39 files, checksums in `datasets/manifests/v1_baseline_manifest.json`) |
| V2 | `datasets/synthetic/v2/` (22 entries, checksums in `datasets/synthetic/v2/dataset_manifest.json`) |
| submission deadline | 25 December 2026, 11:00 Asia/Dhaka |

## Workstreams and checklist

Status is updated in `docs/phase_1_6_completion_report.md`. Priorities follow the brief: P0 critical, P1 important, P2 optional.

| # | work | priority | main outputs |
|---|---|---|---|
| 1 | Verify V1/V2 integrity and the repository state | P0 | `record_v1_baseline.py --check`, V2 manifest check |
| 2 | DhaTraX provenance and measurement verification | P0 | `docs/research/dhatrax_provenance.md`, `docs/audits/traffic_measurement_verification.md`, `datasets/manifests/dhatrax_manifest.json` |
| 3 | Trip accounting reconciliation (V2) | P0 | `docs/audits/trip_accounting_reconciliation.md` |
| 4 | Flow-gap audit | P0 | `docs/audits/traffic_flow_audit.md` |
| 5 | Temporal-variation audit | P0 | `docs/audits/temporal_variation_audit.md` |
| 6 | Travel-time validity (Little's law vs FIFO cumulative curves), timestep and demand sensitivity | P0/P1 | `datasets/calibration/experiments/phase16_*.csv` |
| 7 | Connector and signal-classification audits | P0 | in `docs/audits/final_data_quality_audit.md` |
| 8 | Supplementary real data from OSM: hospitals, emergency facilities, turn restrictions, signals; Dhaka weather | P0/P1 | `datasets/supplementary/*` |
| 9 | Derived network data: adjacency, dependencies, criticality, alternative paths, overlap, OD connectivity, bottlenecks, hospital access, intersection movements, signal approaches | P0/P1 | `datasets/derived/*` |
| 10 | V2.1 calibration: time-of-day signal plans, split and saturation-flow experiments, demand sensitivity, multi-seed confirmation | P1 | `docs/final_calibration_report.md` |
| 11 | V2.1 30-day dataset, features, operational/simulator feature manifests, validation | P1 | `datasets/synthetic/v2_1/`, `datasets/validation/v2_1/` |
| 12 | Scenario data: incident library, emergency requests and profiles, peak profiles, diversion, adoption, signal plans, sensor failures, weather and events, network-impact pairs (with pilots), emergency-priority pairs (with probe pilot), scenario catalog S01–S20 | P0 | `datasets/scenarios/*`, `docs/scenario_catalog.md` |
| 13 | Congestion events and alert targets | P0 | `datasets/derived/congestion_events.parquet`, `congestion_event_targets.parquet` |
| 14 | ML readiness: feature inventory, leakage report, frozen baselines | P0 | `docs/ml/*`, `datasets/validation/v2_1/{leakage_report,baseline_metrics}.json` |
| 15 | V1/V2/V2.1 comparison (20 charts) and dataset selection | P0 | `docs/dataset_v1_v2_v2_1_comparison.md`, `datasets/dataset_registry.json` |
| 16 | Commands: `prepare_data.py --version v2.1`, `prepare_supplementary_data.py`, `prepare_scenarios.py` | P0 | `scripts/` |
| 17 | Tests and validation reports | P0 | `tests/`, `datasets/validation/` |
| 18 | Research review and methodology documents | P0/P1 | `docs/research/*` |
| 19 | Documentation: plan.md, README, handoff, readiness, inventory, feature matrix | P0 | `docs/*`, `plan.md` |
| 20 | Commits and push | P0 | `origin/main` |

## Rules

- V1 and V2 files are never modified. V2.1 is written to `datasets/synthetic/v2_1/`. V1 stays the default of
  `prepare_data.py`. The recommended development dataset is named in `datasets/dataset_registry.json`.
- Engine changes for V2.1 are switched on by configuration only. V2 runs with the same code must reproduce the stored
  V2 tables.
- No result is invented. Result schemas for future algorithms are left empty.
- Inferred signals, assumed timings and proxy demand are labelled as such.
