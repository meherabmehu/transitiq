# Reproducibility

## Environment

| item | version |
|---|---|
| Python | 3.12.10 |
| OSMnx / networkx | 2.2.0 / 3.7 |
| pandas / numpy / pyarrow / scipy | 3.1.2 / 2.5.5 / 27.0.0 / 1.18.1 |
| geopandas / shapely / pyproj | 1.2.1 / 2.2.0 / 3.8.0 |
| matplotlib / PyYAML / pytest | 3.11.2 / 6.0.5 / 9.2.0 |

The exact pins are in `requirements.txt`. The versions used to record V1 are in `datasets/manifests/v1_baseline_manifest.json`.

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows; use bin/activate on Linux/macOS
pip install -r requirements.txt
```

## Commands

| goal | command | runtime (8-core laptop) |
|---|---|---|
| V1 dataset (default; Phase 1 behaviour) | `python scripts/prepare_data.py --version v1 --seed 42` | traffic generation 289 s (recorded in `generation_metadata.json`); downloads, features, scenario smoke runs and validation add to this (not timed) |
| V2 dataset | `python scripts/prepare_data.py --version v2 --seed 42` | about 20 min: generation 905 s (recorded), features about 1 min, validation with the determinism re-runs about 4 min |
| validate only | `python scripts/prepare_data.py --version v2 --validate-only` | about 2 min |
| V1 audits | `python scripts/diagnostics/audit_dataset.py --version v1`, `leakage_audit.py --version v1`, `network_audit.py` | 1–2 min |
| DhaTraX reference | `python scripts/diagnostics/dhatrax_analysis.py` | seconds (needs `download_external.py` first) |
| gridlock experiments | `python scripts/diagnostics/gridlock_experiments.py` | about 20 min |
| calibration | `python scripts/diagnostics/calibration_experiments.py` (or `prepare_data.py --version v2 --calibrate`) | about 20 min |
| ablation | `python scripts/diagnostics/ablation_experiments.py` | about 5 min |
| V1 vs V2 comparison | `python scripts/diagnostics/compare_versions.py` | about 3 min |
| tests | `python -m pytest -q` | seconds |

The experiment scripts reset the demand to the V1 reference level (130,000 trips/day) before applying their multipliers, and
the gridlock experiments use the pre-calibration 180 s cycle. Re-running them therefore reproduces the recorded tables, even
though `config/data_pipeline_v2.yaml` now holds the calibrated values.

## Determinism

- Every random draw comes from seeded `numpy.random.Generator` streams derived from `--seed`: demand, day multipliers,
  incidents, rain, events and observation noise.
- The same seed and configuration give identical tables. The V1 check (day 1 regenerated and compared) is part of
  `validate_datasets.py`. The V2 check is part of `validate_v2.py`:
  - Day 1 is regenerated with seed 42 and is identical to the stored table.
  - Seed 43 differs by 20 % in mean outflow.
  - Engine determinism is also covered by `tests/test_queue_model_v2.py`.
- V1 integrity: `datasets/manifests/v1_baseline_manifest.json` records the SHA-256 of all 39 V1 files at the Phase 1.5 baseline
  commit `af39fd6`. Re-run `python scripts/diagnostics/record_v1_baseline.py --check` to compare.
- V1 regeneration check (24 December 2026): `generate_traffic.py --version v1 --seed 42 --days 30` was run with the
  Phase 1.5 code into a scratch folder. All 8 traffic parquet files are byte-identical to the SHA-256 values in
  `datasets/manifests/v1_baseline_manifest.json`, including `historical_traffic.parquet` (`a725b8c6…`). The run took
  801.5 s because other jobs were running at the same time; the recorded single-job time is 289 s.
- V2 full regeneration check (24 December 2026, Phase 1.6 Issue 11): the 30-day V2 dataset and its features were
  regenerated into a scratch folder (`generate_traffic.py --output-dir`, `build_features.py --data-dir`) and compared with
  `scripts/diagnostics/compare_regeneration.py`. 13 of 14 files, including `historical_traffic.parquet` and
  `traffic_features.parquet`, are byte-identical and equal to the SHA-256 values in `dataset_manifest.json`;
  `generation_metadata.json` differs only in `command`, `generated_utc` and `runtime_s`. Result:
  `datasets/validation/v2/reproducibility_30day.json`.
- V2.1 determinism: `validate_v2.py --version v2.1` regenerates day 1 and finds it identical; seed 43 differs.
- Supplementary data (24 December 2026): `python scripts/preprocessing/build_supplementary.py` re-run from the cached raw
  downloads in `datasets/raw/supplementary/` reproduced all 13 output files byte for byte (hospitals, facilities, signals,
  restrictions, weather, summary, hospital access mapping, intersection movements, signal approaches). A fresh Overpass
  download on another date can differ, because OSM changes.
- V2 provenance: `datasets/synthetic/v2/generation_config.json` stores the full resolved configuration and its SHA-256.
  `datasets/synthetic/v2/dataset_manifest.json` stores file checksums.

## Files kept out of Git

The large tables are reproducible with the commands above and are listed in `.gitignore`:

- `historical_traffic.parquet`, `traffic_features.parquet` and `traffic_targets.parquet`, for V1, V2 and V2.1
- the extracted DhaTraX folder (`Traffic_Analysis/`), rebuilt from the committed zip

Small companion tables, samples (`datasets/samples/`, `datasets/samples/v2/`), validation reports and calibration outputs
are committed.

## Known sources of non-reproducibility

- OSM data change over time. `download_osm_network.py` caches the GraphML, and its checksum is in the V1 manifest. A fresh
  download on another date can give a different network.
- Floating-point summation order can differ across numpy builds. Stored counts are rounded to 3 decimals, so the V2
  conservation checks allow the rounding bound: 0.0026 vehicles for 5 summed columns and 0.0016 for 3.
- Runtimes depend on the machine.
