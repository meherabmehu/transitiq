# Machine learning (Phase 2B): congestion prediction

Served: XGBoost per horizon (5 / 15 / 30 min), `models/prediction/pred-v2.1-2026.12.24/`, via
`backend/app/services/prediction.py` (`build_prediction_service(ctx)`); alerts via `backend/app/services/alerts.py`.

All data are **SYNTHETIC** (V2.1 queue-model output). No model here has been validated on real Dhaka traffic;
there is no independent real-world holdout. Read [docs/ml/ml_dataset_readiness.md](../docs/ml/ml_dataset_readiness.md)
first (signal-cycle aliasing makes short-horizon accuracy optimistic), then the reports:

- [docs/ml/prediction_model_report.md](../docs/ml/prediction_model_report.md): baselines, candidate models, selection,
  test metrics, intervals, classification, alerts
- [docs/ml/issue13_robustness_report.md](../docs/ml/issue13_robustness_report.md): signal-jitter dataset and stress tests

## Layout

| Path | Purpose |
|---|---|
| `features/dataset.py` | loads V2.x feature / target tables (row = interval x 517 + sim_edge_index), explicit feature order, derived same-slot features |
| `training/leakage.py` | re-runs the Phase 1.6 leakage checks + checks for the derived features (unchanged thresholds) |
| `training/train.py` | baselines, ridge / HistGradientBoosting / XGBoost per horizon, validation selection, test metrics, conformal intervals, 15-min classifier, artifacts |
| `evaluation/metrics.py` | MAE / RMSE / median AE / bias with counts, breakdowns, classification and lead-time metrics (no MAPE) |
| `evaluation/robustness.py` | Issue 13: canonical-trained models on the jitter dataset, incidents, rain, missing / delayed sensors |
| `evaluation/classification_onset.py` | 15-min classification on not-yet-congested rows |
| `evaluation/robustness_retrain.py` | experimental XGBoost trained on jitter days (never served) |
| `evaluation/report_tables.py` | prints the report tables from the results JSON |
| `evaluation/alerts_eval.py` | runs `backend/app/services/alerts.py` over the test days against the derived congestion events |
| `data/generate_signal_jitter.py`, `data/finalize_signal_jitter.py` | experimental dataset `datasets/synthetic/v2_1_exp_signal_jitter/` |
| `evaluation/results/*.json` | machine-readable results quoted by the reports |
| `../models/prediction/<version>/` | served artifacts + `metadata.json` (feature order, config, seed, dataset checksums, metrics, intervals) |

## Reproduce (repository root, Windows: `.venv/Scripts/python.exe -X utf8`)

```bash
# needs the local-only V2.1 tables: python scripts/prepare_data.py --version v2.1 --seed 42
python ml/training/train.py                       # leakage audit, models, artifacts, prediction_results.json
python ml/data/generate_signal_jitter.py          # ~13 min, experimental dataset (Issue 13)
python scripts/preprocessing/build_features.py --version v2.1 --data-dir datasets/synthetic/v2_1_exp_signal_jitter
python ml/data/finalize_signal_jitter.py          # validation.json + dataset_manifest.json
python ml/evaluation/robustness.py                # robustness_results.json
python ml/evaluation/robustness_retrain.py        # robustness_retrain.json (experimental)
python ml/evaluation/classification_onset.py      # classification_onset.json
python ml/evaluation/alerts_eval.py               # alert_results.json
python ml/evaluation/report_tables.py prediction  # tables of docs/ml/prediction_model_report.md (robustness: Issue 13 report)
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_prediction_service.py tests/test_alerts_service.py
```

## Rules

- Inputs: only `datasets/manifests/operational_features.json` (manifest order) + two derived features
  (`speed_hist_target_slot`, `speed_hist_target_minus_current`, both from strictly earlier days). Simulator-only
  columns are refused by the loader and by the backend service.
- Split: `datasets/synthetic/v2_1/split_manifest.json` (train days 1-21, validation 22-25, test 26-30, 30-min gaps);
  selection on validation, test reported once.
- Scores of the 15-min classifier are uncalibrated scores, not probabilities. Intervals are split-conformal on
  validation residuals; their coverage is measured on the synthetic test split only.
- Never overwrite canonical datasets; experimental data go to `datasets/synthetic/v2_1_exp_*/`.
