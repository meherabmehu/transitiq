# Feature leakage and target audit

- Evidence: `datasets/validation/v1/leakage_audit.json` (from `scripts/diagnostics/leakage_audit.py --version v1`) and, for V2,
  `datasets/validation/v2/{feature_validation,target_validation,split_validation}.json`.
- No model is trained. The reference predictors below are fixed rules that show how hard the targets are.

## 1. Inventory (actual column counts)

| table | columns |
|---|---|
| V1 `traffic_features.parquet` | 2 keys (`timestamp`, `road_id`) + **29 features** |
| V1 `traffic_targets.parquet` | 2 keys + **5 targets**: `target_speed_5min`, `target_speed_15min`, `target_speed_30min`, `target_travel_time_15min`, `target_congestion_15min` |
| V2 `traffic_features.parquet` | 2 keys + 32 features: the V1 features, plus `observation_age_intervals`, `control_type_code`, `is_junction_connector`; `capacity_vph` is the V2 capacity |
| V2 `traffic_targets.parquet` | 2 keys + 7 targets: the V1 targets, plus `target_congestion_class_15min` and `target_true_speed_15min` |

Earlier descriptions spoke of "31 inputs / 7 targets". Those counts included the key columns. They are corrected here.

## 2. Temporal leakage: none found

The checks are in `scripts/validation/validate_datasets.py` (V1) and `scripts/validation/validate_v2.py` (V2). Both
recompute the values from `historical_traffic` rather than trusting the feature code.

- Lags equal the observation at t−k, and rolling means cover t−w+1 … t only.
- `speed_hist_same_slot` uses strictly earlier days of the same day type. It is null on the first day of each type.
- Targets equal the observation at t+h. They are null when the future observation is missing, the road is closed, or t+h is
  past the end of the dataset.
- Splits are by whole timestamps, with a 6-interval gap before validation and before test. No target crosses a split
  boundary.

## 3. Target redundancy (V1 and V2)

| target | finding |
|---|---|
| `target_travel_time_15min` | equals `length_m / target_speed_15min × 3.6` (max relative difference 0.3 %, which is float32 rounding) |
| `target_congestion_15min` | the V1 four-level threshold of `target_speed_15min / free_flow_speed_kph`; agreement 100 % |

These are not independent tasks. A model that predicts speed gets both for free. They are kept for compatibility and
documented as derived (`split_manifest.json → derived_targets` in V2).

## 4. Privileged information

- `queue_vehicles` (from `queue_length_vehicles`) equals the simulator's true queue rounded to 0.01 (max absolute
  difference 0.001). Only missingness is applied. No real loop detector or camera measures a per-edge queue without error.
- `capacity_utilization` divides observed flow by the *effective* capacity, which already includes the incident capacity
  multiplier. It therefore partly encodes incident severity.
- These features stay in the tables so V1 and V2 can be compared. Phase 2 experiments should report results with and
  without them.

## 5. Signal strength in V1: the targets are dominated by static road differences

| feature | Spearman with `target_speed_15min` (days 11–12) |
|---|---|
| `free_flow_speed_kph` (static) | 0.958 |
| `speed_roll_mean_60min` | 0.929 |
| `speed_kph` (current) | 0.923 |
| `capacity_vph` (static) | 0.719 |

| reference predictor, 15 min ahead (MAE, km/h) | train | validation | test |
|---|---|---|---|
| persistence (speed at t) | 1.21 | 1.20 | 1.21 |
| same-slot history | 1.20 | 1.27 | 1.05 |
| constant free-flow speed of the road | 1.59 | 1.37 | 1.55 |
| target standard deviation | 6.46 | 5.86 | 6.44 |

Ignoring all traffic information and predicting each road's free-flow speed is almost as good as persistence. The V1
targets carry very little congestion signal. A Phase 2 model evaluated on V1 would mostly learn road identity. V2 has to
be judged on whether it restores a time-varying signal; see `docs/dataset_v1_vs_v2.md`.

## 6. Class balance

| V1 four-level share of 15-min target | free | light | moderate | severe |
|---|---|---|---|---|
| train | 97.7 % | 0.11 % | 0.21 % | 1.95 % |
| validation | 98.6 % | 0.08 % | 0.12 % | 1.24 % |
| test | 97.7 % | 0.11 % | 0.21 % | 1.93 % |

No resampling is applied in V1 or V2. The test split keeps its original distribution.

## 7. V2 results (`datasets/validation/v2/leakage_audit.json`)

- Temporal leakage: none. All 24 V2 feature, target and split checks pass (`datasets/validation/v2/quality_report.md`).
  Ground-truth columns (`true_*`, delay components, `true_standstill`) are excluded from the features, and a test checks it.
- Derived targets are unchanged: the travel-time target max relative difference is 0.3 %, and congestion agreement is 99.999 %.
- The privileged queue remains: the observed queue minus the true queue is at most 0.005 vehicles.

| feature | Spearman with `target_speed_15min` (V2, days 11–12) |
|---|---|
| `speed_lag_5min` | 0.976 |
| `speed_roll_mean_60min` | 0.973 |
| `speed_hist_same_slot` | 0.952 |
| `capacity_vph` (static) | 0.553 |
| `control_type_code` (static) | −0.523 |
| `free_flow_speed_kph` (static) | 0.363 |
| `hour_sin`, `hour_cos`, `is_peak_hour` | ≤ 0.004 in absolute value |

| reference predictor, 15 min ahead (MAE, km/h) | train | validation | test |
|---|---|---|---|
| persistence (speed at t) | 1.64 | 1.64 | 1.64 |
| same-slot history | 1.54 | 1.50 | 1.45 |
| constant free-flow speed of the road | 7.99 | 7.96 | 7.95 |
| target standard deviation | 11.12 | 11.07 | 11.13 |

Reading:

- Unlike V1, the free-flow speed of a road no longer predicts its speed: the constant predictor has an MAE of 7.95 vs 1.55 in V1.
- The variation now comes from signal control and queues. It is still mostly between roads rather than over the day:
  hour features have almost no rank correlation with the target, and persistence is hard to beat.
- See `docs/dataset_v1_vs_v2.md` §4 for the cause (fixed-time signal delay at all hours).
- V2 class shares of the 15-min class target are stable across splits: free 68.7–68.9 %, light 9.8 %, moderate 7.9 %,
  heavy 6.6 %, severe 6.8–7.0 %. No resampling is applied.
