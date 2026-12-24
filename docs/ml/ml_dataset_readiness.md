# ML dataset readiness (V2.1, with V2 for comparison)

Status: the feature and target tables are **structurally ready** for Phase 2 model development: documented, leakage-checked and split chronologically, with frozen baselines. No model was trained in Phase 1.6. Readiness here means the data can be used correctly; it says nothing about real-world prediction accuracy, because every record is synthetic.

Commands: `python scripts/diagnostics/ml_readiness.py --version v2.1` (and `--version v2`). Outputs: `datasets/manifests/{feature_inventory,operational_features,simulator_features}.json`, `datasets/validation/<version>/leakage_report.json`, `baseline_metrics.json`. Feature inventory: [feature_inventory.md](feature_inventory.md).

## 1. Splits

| Split | Start | End | Timestamps | Rows |
|---|---|---|---|---|
| train | 2026-09-01 00:00:00+06:00 | 2026-09-21 23:25:00+06:00 | 6,042 | 3,123,714 |
| validation | 2026-09-22 00:00:00+06:00 | 2026-09-25 23:25:00+06:00 | 1,146 | 592,482 |
| test | 2026-09-26 00:00:00+06:00 | 2026-09-30 23:55:00+06:00 | 1,440 | 744,480 |

Chronological, no shuffling. 6 intervals (30 min) are dropped before each boundary, so no 30-min target crosses into the next split. Feature validation: 10/10 checks passed (`datasets/validation/v2_1/feature_validation.json`).

## 2. Leakage checks (measured on two days of data, row groups 10-11)

| Check | V2 | V2.1 | Evidence (V2.1) |
|---|---|---|---|
| negative_time_shift_in_inputs | pass | pass | {"speed_lag_5min_equals_speed_t_minus_1": 1.0, "speed_lag_15min_equals_speed_t_minus_3": 1.0, "speed_lag_5min_equals_speed_t_plus_1": 0.00032602889864663325, "pass_rule": "first ~1, last << 1"} |
| centered_rolling_windows | pass | pass | {"roll15_equals_trailing": 1.0, "roll15_equals_centred": 0.0005393525073149684, "roll15_equals_trailing_at_1e-6_all_rows": 0.7491173674539536, "comparison": "tolerance 1e-4 km/h (float32 feature vs float64 recomputation), first 2 intervals per road of the s… |
| future_labels_in_features | pass | pass | {"max_share_equal_feature_vs_target": 0.00042246546691091175, "target_speed_15min_equals_speed_t_plus_3": 1.0, "target_speed_5min_equals_speed_t_plus_1": 1.0} |
| global_normalization_using_future | pass | pass | {"normalized_columns": [], "note": "build_features applies no global scaling; ratios use static free-flow speed; hour_sin/cos are deterministic calendar encodings. Any scaler must be fitted on the training split only."} |
| backward_filled_future_measurements | pass | pass | {"speed_present_when_missing_share": 0.0, "missing_speed_equals_next_valid_share": null} |
| future_incident_knowledge | pass | pass | {"incident_active_rows_outside_any_incident_window": 0, "known_in_advance_flag_share": 0.13636363636363635, "note": "incident_active is set only inside [start, end); no detection delay is modelled (optimistic)"} |
| future_weather_information | pass | pass | {"rain_feature_equals_same_time_weather": 1.0, "rain_feature_equals_next_interval_weather": 1.0} |
| target_derived_variables | pass | pass | {"features_with_abs_spearman_ge_0_999_vs_target_speed_15min": [], "derived_targets_not_independent": ["target_travel_time_15min", "target_congestion_15min", "target_congestion_class_15min"]} |
| scenario_id_shortcuts | pass | pass | {"id_columns_in_features": []} |
| ground_truth_used_as_observed | handled | handled | {"queue_vehicles_minus_true_queue_max_abs": 0.0050048828125, "true_columns_in_features": [], "decision": "queue_vehicles, downstream_queue_mean and capacity_utilization are excluded from the operational set"} |
| prediction_labels_at_correct_timestamps | pass | pass | 1.0 |
| future_graph_statistics | pass | pass | {"neighbour_features": "computed from the same-timestamp observed speeds of directed neighbours", "derived_bottlenecks": "datasets/derived/bottlenecks.parquet rows with ml_safe = True use the training period only", "derived_criticality": "structural metrics… |

`ground_truth_used_as_observed` is handled by exclusion: the privileged columns `queue_vehicles`, `capacity_utilization` and `downstream_queue_mean` exist in the feature table but are excluded from the operational set.

**Correction made in Phase 1.6.** The first run reported `centered_rolling_windows` as failed (75 % of rows equal to a trailing mean, 0.05 % to a centred one). The cause was the check, not the feature: the feature is a float32 mean, the check recomputed it in float64 and compared at 1e-6 km/h, below float32 resolution at 30 km/h (1.9e-6), and the first two intervals of the 2-day sample lack the previous day's history. At 1e-4 km/h with those rows excluded, 100 % of rows equal the trailing mean and 0.05 % the centred mean. The pass rule (> 0.999) was not changed; the raw 1e-6 figure is still reported in the file.

**Remaining optimistic assumption:** `incident_active` and `road_closed` are known instantly (no detection delay). Models evaluated on incident periods will look better than they would with real reporting delays.

## 3. Frozen baselines (MAE, km/h, connectors excluded)

| Version | Split | Horizon | Persistence | Same-slot history (target time) | Same-slot history (current time, for comparison) | Road average (train) |
|---|---|---|---|---|---|---|
| v2 | validation | 5min | 1.907 | 0.942 | 1.813 | 1.485 |
| v2 | validation | 15min | 1.909 | 0.942 | 1.813 | 1.484 |
| v2 | validation | 30min | 2.023 | 0.942 | 1.926 | 1.484 |
| v2 | test | 5min | 1.911 | 0.871 | 1.766 | 1.482 |
| v2 | test | 15min | 1.915 | 0.871 | 1.769 | 1.482 |
| v2 | test | 30min | 2.024 | 0.871 | 1.882 | 1.482 |
| v2.1 | validation | 5min | 1.814 | 0.926 | 1.711 | 1.714 |
| v2.1 | validation | 15min | 1.670 | 0.926 | 1.542 | 1.714 |
| v2.1 | validation | 30min | 1.774 | 0.926 | 1.640 | 1.714 |
| v2.1 | test | 5min | 1.817 | 0.858 | 1.663 | 1.716 |
| v2.1 | test | 15min | 1.671 | 0.858 | 1.493 | 1.716 |
| v2.1 | test | 30min | 1.774 | 0.858 | 1.595 | 1.715 |

Peak, off-peak, incident and road-type breakdowns are in `baseline_metrics.json`. The test split is frozen: it must not be used for tuning.

**Correction made in Phase 1.6.** The earlier `same_slot_history` baseline used the history of the slot of time t to predict t + h. The correct historical baseline uses the slot of the target time; that value is causal (the mean over strictly earlier days) and is now `same_slot_history_target_time`. The old variant is kept, renamed, for comparison. The `same_slot_history` reference predictor in `datasets/validation/<version>/target_validation.json` (written by `validate_v2.py` to describe target difficulty, not a pass/fail check) still uses the current-time definition; read it as the current-time variant.

## 4. Finding: signal-cycle aliasing in the 5-minute aggregates

Fixed-time cycles that do not divide the 300 s reporting interval make each 5-minute mean contain a periodic share of red time. The mean absolute change of observed speed after k intervals (two days, connectors excluded, `signal_cycle_aliasing` in `baseline_metrics.json`):

| Version | Period | k=1 | k=2 | k=3 | k=4 | k=5 | k=6 |
|---|---|---|---|---|---|---|---|
| v2 | night_00_06 | 1.730 | 1.794 | 1.705 | 1.220 | 1.706 | 1.786 |
| v2 | day_08_20 | 1.969 | 2.063 | 1.969 | 1.060 | 1.974 | 2.070 |
| v2.1 | night_00_06 | 1.637 | 1.620 | 1.219 | 1.618 | 1.620 | 1.253 |
| v2.1 | day_08_20 | 1.969 | 2.063 | 1.969 | 1.060 | 1.974 | 2.070 |

The error drops at k·300 s = a multiple of the cycle: lag 4 (1,200 s = 5 × 240 s) in the day, and lag 3 and 6 (900 s = 10 × 90 s) at night in V2.1. This is why V2.1 persistence is better at 15 min than at 5 min. Because 240 s and 90 s both divide 86,400 s and the signal offsets are fixed, every road's signal phase repeats at the same clock time every day, so same-slot history captures the phase as well as the daily profile. On the V2.1 test days the target-time slot baseline reduces the 15-min persistence error by 64 % on the 73 signal-controlled approaches (2.017 → 0.719 km/h) and by 43 % on the other roads (1.576 → 0.896 km/h). Observation noise averaged over days and the deterministic demand profile also contribute; the split between causes was not quantified.

Consequences for Phase 2:

* Synthetic short-horizon accuracy is inflated by a deterministic artefact that real signals (variable cycles, drifting offsets, manual control) do not reproduce in this form. Report it, and never present synthetic MAE as real-world accuracy.
* Always compare models with the target-time same-slot baseline, not only with persistence. A model that does not beat it has not learnt anything beyond the daily pattern.
* Report results on the signal-controlled and congested subsets separately.
* Possible engine change for a later version (not made in Phase 1.6, it would need recalibration): randomise signal offsets per day, or report 15-minute aggregates.

## 5. Readiness summary

| Aspect | Status |
|---|---|
| Feature documentation | complete (34 columns, 0 undocumented) |
| Operational / simulator separation | frozen manifests (28 / 31 features) |
| Leakage checks | 11 pass, 1 handled by exclusion, on V2 and V2.1 |
| Chronological splits with horizon gap | yes (6 intervals) |
| Frozen baselines | yes, by horizon, split and subset |
| Real-world validity of accuracy | **not established** (synthetic data, no independent holdout) |
