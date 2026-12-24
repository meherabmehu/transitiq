# Phase 1.5 plan: dataset audit, calibration and V2 dataset

Phase 1.5 covers dataset work only. Backend, frontend, production routing, model training and deployment are out of
scope. Phase 2 does not start until it is explicitly authorised.

## Baseline

| item | value |
|---|---|
| baseline commit | `af39fd652cea0a14e5be0e82188d469ec6595a87` ("updating the dataset manifest checksums") |
| V1 dataset | `datasets/synthetic/` (kept unchanged at the original paths) |
| V1 checksum record | `datasets/manifests/v1_baseline_manifest.json` (39 files, SHA-256; 0 mismatches against the Phase 1 manifest) |
| V1 command | `python scripts/prepare_data.py --version v1 --seed 42` (default; same outputs as Phase 1) |
| V2 command | `python scripts/prepare_data.py --version v2 --seed 42` |

## Work packages

| # | package | outputs | status |
|---|---|---|---|
| 1 | Preserve V1 (record checksums and schema) | `scripts/diagnostics/record_v1_baseline.py`, `datasets/manifests/v1_baseline_manifest.json` | done |
| 2 | Independent V1 audit (structure, integrity, statistics) | `scripts/diagnostics/audit_dataset.py`, `datasets/validation/v1/*.json`, `docs/audits/phase1_dataset_audit.md` | done |
| 3 | Road network and demand audit (GIS) | `scripts/diagnostics/network_audit.py`, `docs/audits/road_network_audit.md`, `docs/audits/figures/` | done |
| 4 | DhaTraX verification and comparable measures | `scripts/diagnostics/dhatrax_analysis.py`, `datasets/calibration/dhatrax_*`, `docs/audits/dhatrax_verification.md` | done |
| 5 | Feature leakage audit | `scripts/diagnostics/leakage_audit.py`, `docs/audits/feature_leakage_audit.md` | done |
| 6 | Gridlock root-cause diagnosis (controlled experiments) | `scripts/diagnostics/{sim_harness,gridlock_experiments}.py`, `datasets/calibration/experiments/gridlock_*`, `docs/audits/gridlock_root_cause.md` | done |
| 7 | Research on calibration inputs | `docs/research/traffic_calibration_sources.md` | done |
| 8 | V2 engine (junction connectors, signal cycles, no vehicle deletion) | `scripts/generation/queue_model_v2.py`, `config/data_pipeline_v2.yaml` | done |
| 9 | Calibration against DhaTraX (staged, with sensitivity checks) | `scripts/diagnostics/calibration_experiments.py`, `datasets/calibration/selected/`, `docs/calibration_report.md` | done |
| 10 | V2 dataset generation, features, validation | `datasets/synthetic/v2/`, `datasets/validation/v2/`, `scripts/validation/validate_v2.py` | done |
| 11 | V1 vs V2 comparison | `scripts/diagnostics/compare_versions.py`, `datasets/calibration/comparisons/` , `docs/dataset_v1_vs_v2.md` | done |
| 12 | Regression tests | `tests/test_queue_model_v2.py` (16), `tests/test_datasets_v2.py` (7); results in `datasets/validation/v2/test_results.txt` | done |
| 13 | Documentation (methodology, limitations, reproducibility, completion report) | `docs/*.md`, `plan.md`, `README.md`, `datasets/README.md` | done |

## Rules followed

- V1 files are never overwritten. V2 is written to `datasets/synthetic/v2/` and `datasets/validation/v2/`.
- Congestion is never removed by deleting vehicles or by lowering demand alone. Demand is a calibration parameter and
  is reported together with the capacity and signal parameters it trades off against.
- Validation thresholds are not changed to make checks pass. Two V2 checks were corrected after the first full run, and
  both corrections are recorded in `scripts/validation/validate_v2.py` and `docs/phase_1_5_completion_report.md`:
  - The conservation tolerance (1e-3) was below the 3-decimal storage rounding of the counts it sums. It is now the
    rounding bound (5 × 0.0005 and 3 × 0.0005, plus float32 slack). The engine's exact conservation is tested separately.
  - The observation-age check read missingness from `data_quality_flag`, which hides a missing sensor on closed roads
    (1 row). It now reads the sensor mask.
- DhaTraX is a contextual calibration reference (three camera approaches, three single days). It is not ground truth
  for the 517 simulated roads, and no part of it is used as independent test data.
- Every number in the reports comes from a script in `scripts/diagnostics/` or `scripts/validation/` and can be
  regenerated.
