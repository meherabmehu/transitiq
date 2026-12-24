# Machine learning (Phase 2 and later, not started)

Congestion prediction. Plan: `plan.md` sections 41-46.

Inputs (recommended version V2.1, resolved through `datasets/dataset_registry.json`):

- `datasets/synthetic/v2_1/traffic_features.parquet`, `traffic_targets.parquet`, `split_manifest.json`
- feature sets: `datasets/manifests/operational_features.json` (the only set allowed in the product) and
  `simulator_features.json` (experimental upper bound)
- frozen baselines and leakage checks: `datasets/validation/v2_1/baseline_metrics.json`, `leakage_report.json`

Read [docs/ml/ml_dataset_readiness.md](../docs/ml/ml_dataset_readiness.md) first: all data are synthetic, and the
signal-cycle aliasing in the 5-minute aggregates makes short-horizon accuracy optimistic.
