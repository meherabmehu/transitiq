# Congestion alert methodology (Phase 1.6, brief §18)

- Script: `scripts/preprocessing/build_congestion_events.py --version v2.1`.
- Outputs:
  - `datasets/derived/congestion_events.parquet`
  - `datasets/derived/congestion_event_targets.parquet`
  - `datasets/derived/congestion_events_summary.json`

Alert evaluation schema (empty until predictions exist): `datasets/scenarios/result_schemas.json#congestion_alert_results`.

## 1. Levels

Levels are computed from the **ground-truth** speed ratio *r* = true_speed / free-flow speed of each non-connector road and interval.

| level | rule |
|---|---|
| Closed | `road_closed`. Kept separate from congestion severity and never counted as congestion |
| Critical | *r* < 0.15, or a true standstill (≥ 90 % storage, outflow < 10 % of capacity) |
| Warning | 0.15 ≤ *r* < 0.30 |
| Watch | 0.30 ≤ *r* < 0.50 |
| Normal | *r* ≥ 0.50 |
| Unknown | the observation is missing at that interval (`observed_level` only; the true level is still known for evaluation) |

The thresholds reuse the V2 five-class boundaries: free ≥ 0.75, light ≥ 0.50, moderate ≥ 0.30, heavy ≥ 0.15, severe below. The alert
levels merge free and light into Normal.

## 2. Events and hysteresis

Raw levels switch often near a threshold, so a consecutive-interval rule with a dead band is applied:
- **Start:** 2 consecutive intervals at Warning or Critical. The event starts at the first of the two.
- **End:** 2 consecutive intervals with *r* ≥ 0.35 (exit threshold = Warning threshold + 0.05) and the road not closed.
- The event state is held between start and end.

The summary file reports how many fewer level switches the event state has than the raw levels (`switch_reduction_by_hysteresis`).

### Event record fields

| field | meaning |
|---|---|
| `event_id`, `road_id` | identifiers |
| `event_start`, `event_end`, `duration_minutes` | timing |
| `maximum_severity`, `minimum_speed`, `minimum_speed_ratio`, `maximum_queue` | severity |
| `incident_id`, `incident_associated` | incident overlapping the event or ending within 30 min before it (otherwise the event is non-incident congestion) |
| `peak_period` | whether the event is in a peak period |
| `data_quality` | complete, or partially missing observations |
| `queue_growth_first_15min_veh`, `sudden_onset` | queue growth; `sudden_onset` means Normal directly before the event |
| `repeated_within_60min`, `minutes_since_previous_event` | repeated events |
| `recovery_minutes_to_normal` | time after the event end until Normal |

## 3. Prediction labels (targets only)

For each (road, timestamp), with labels taken strictly from later intervals of the same road:

| label | definition |
|---|---|
| `congestion_within_5min` / `15min` / `30min` | the event state holds in any of the next 1 / 3 / 6 intervals |
| `heavy_onset_within_15min` | not Critical now, and Critical in any of the next 3 intervals |
| `recovery_within_15min` | in an event now, and the event state ends within the next 3 intervals (defined only for rows currently in an event) |
| `level_plus_15min_true` | true level at t+3 |

- Labels are null where the future window extends beyond the data.
- Each row carries the chronological `split`: train, validation, test, or gap_excluded. The same 6-interval gaps as the feature split apply, so a 30-minute label never crosses a split boundary.
- **Usage rule:** these columns are targets (`usage = target_only_never_an_input`). Current-time inputs must come from the operational feature set (`datasets/manifests/operational_features.json`). `level_now_true` is ground truth and is not an input either.

## 4. Future alert evaluation (Phase 4)

Alert records follow `congestion_alert_results`:
- `alert_id`, `road_id`, `prediction_timestamp`, `prediction_horizon`
- `predicted_level`, `actual_level`
- `event_start`, `warning_lead_time`
- `false_alarm`, `missed_event`, `prediction_confidence`

All of these fields stay empty until a model produces predictions.

### Metrics

| metric | definition |
|---|---|
| precision | alerts followed by an event within the horizon / all alerts |
| recall | events preceded by at least one alert within the horizon / all events |
| F1 | 2PR / (P + R) |
| false alarm rate | false alerts / road-intervals not followed by an event |
| missed-event rate | 1 − recall |
| warning lead time | event_start − first alert time (median and distribution; only for detected events) |
| alert frequency | alerts per road per day |
| duplicate alert rate | alerts issued while an alert for the same road and event is already active / all alerts |

Evaluation uses the test split only, excludes junction connectors, and reports results separately for incident-associated and non-incident events.
