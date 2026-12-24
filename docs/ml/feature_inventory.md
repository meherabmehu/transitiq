# ML feature inventory (V2.1)

Generated from `datasets/manifests/feature_inventory.json` (`python scripts/diagnostics/ml_readiness.py --version v2.1`). Every column of `datasets/synthetic/v2_1/traffic_features.parquet` is listed; none is undocumented. All values are **synthetic**.

Two feature sets are frozen as manifests:

* **Operational** (`datasets/manifests/operational_features.json`, 28 features): information reasonably available at prediction time in a real deployment. Row filter: `is_junction_connector == False`. This is the only set the Phase 2 prediction service may load.
* **Simulator upper bound** (`datasets/manifests/simulator_features.json`, 31 features): the operational set plus `queue_vehicles`, `capacity_utilization`, `downstream_queue_mean`. Label: "EXPERIMENTAL UPPER BOUND - uses privileged simulator state not observable in the real world". Use only to measure how much privileged state would help, never in the product.

Notes from the operational manifest: incident_active / road_closed assume instant knowledge (no detection delay): optimistic; flow_vph is available only on instrumented roads in reality.

| Feature | Unit | Source | Calculation | Real-world availability | Leakage risk | Missing values | Use |
|---|---|---|---|---|---|---|---|
| `timestamp` | | key | join key | | | | key |
| `road_id` | | key | join key | | | | key |
| `speed_kph` | km/h | observable | reported space-mean speed with sensor noise and missingness | probe / camera speed (plausible) | low | keep NaN + is_observation_missing | operational |
| `speed_ratio` | - | observable | speed_kph / free_flow_speed_kph | plausible (free-flow estimated) | low | NaN with speed | operational |
| `flow_vph` | veh/h | observable | noisy outflow x 12 | loop / camera counts on instrumented roads only | low | NaN | operational (limited coverage in reality) |
| `queue_vehicles` | veh | simulator | simulator queue rounded, missingness only (no noise) | not measurable network-wide | high (privileged ground truth) | NaN | simulator_only |
| `capacity_utilization` | - | simulator | volume / effective capacity (uses simulator effective capacity incl. incident and rain multipliers) | not observable | medium (privileged capacity state) | NaN | simulator_only |
| `speed_lag_5min` | km/h | observable | speed_kph at t-1 | plausible | low | NaN | operational |
| `speed_lag_10min` | km/h | observable | speed_kph at t-2 | plausible | low | NaN | operational |
| `speed_lag_15min` | km/h | observable | speed_kph at t-3 | plausible | low | NaN | operational |
| `flow_lag_5min` | veh/h | observable | flow_vph at t-1 | limited coverage | low | NaN | operational |
| `speed_roll_mean_15min` | km/h | observable | trailing mean of speed t-2..t (no future) | plausible | low | mean of available | operational |
| `speed_roll_mean_60min` | km/h | observable | trailing mean of speed t-11..t | plausible | low | mean of available | operational |
| `speed_hist_same_slot` | km/h | observable | mean speed of the same 5-min slot on strictly earlier days of the same day type | plausible | low | NaN on first day | operational |
| `upstream_speed_ratio_mean` | - | observable | mean speed ratio of upstream neighbours at t | plausible where neighbours instrumented | low | NaN | operational |
| `downstream_speed_ratio_mean` | - | observable | mean speed ratio of downstream neighbours at t | plausible | low | NaN | operational |
| `downstream_queue_mean` | veh | simulator | mean simulator queue of downstream neighbours | not measurable | high (privileged) | NaN | simulator_only |
| `incident_active` | bool | context | incident active at t on the edge (known instantly: no detection delay) | with reporting delay in reality | medium (no detection delay) | False | operational (optimistic) |
| `road_closed` | bool | context | edge closed at t | with reporting delay | medium | False | operational (optimistic) |
| `rain_intensity` | mm/h | context | network-wide synthetic rain at t | weather feed | low | 0 | operational |
| `is_observation_missing` | bool | observable | observation missing at t | yes | low | - | operational |
| `observation_age_intervals` | intervals | observable | intervals since the last valid observation | yes | low | - | operational |
| `hour_sin` | - | calendar | sin(2 pi minute_of_day / 1440) | yes | none | - | operational |
| `hour_cos` | - | calendar | cos(2 pi minute_of_day / 1440) | yes | none | - | operational |
| `day_of_week` | 0=Mon | calendar | - | yes | none | - | operational |
| `is_weekend` | bool | calendar | Friday / Saturday | yes | none | - | operational |
| `is_peak_hour` | bool | calendar | 08-11 and 16-20 | yes | none | - | operational |
| `road_type_code` | code | static | OSM highway class | yes | none | - | operational |
| `free_flow_speed_kph` | km/h | static | class default / OSM maxspeed estimate | estimated | none (static) | - | operational |
| `capacity_vph` | veh/h | static | estimated capacity (V1 method) | estimated | none (static) | - | operational |
| `lanes` | lanes | static | OSM or imputed | estimated | none | - | operational |
| `length_m` | m | static | OSM geometry | yes | none | - | operational |
| `control_type_code` | code | static | signalized / inferred / unsignalized / midblock / connector | partly inferred | low (inferred signals) | - | operational |
| `is_junction_connector` | bool | static | edge < 25 m | yes | none | - | filter (exclude from evaluation) |

## Targets (`traffic_targets.parquet`)

| Target | Definition |
|---|---|
| `target_speed_5min` | observed speed at t+1 (noisy, may be missing) |
| `target_speed_15min` | observed speed at t+3 |
| `target_speed_30min` | observed speed at t+6 |
| `target_travel_time_15min` | reported travel time at t+3 (deterministic: length / target_speed_15min; not independent) |
| `target_congestion_15min` | V1 four-level class at t+3 (deterministic from target_speed_15min; not independent) |
| `target_congestion_class_15min` | V2 class at t+3 (from the observed speed ratio) |
| `target_true_speed_15min` | ground-truth speed at t+3 (evaluation of denoising; simulator-only) |

`target_travel_time_15min` and `target_congestion_15min` are deterministic functions of `target_speed_15min`: they are not independent targets and must not be reported as separate prediction successes. `target_true_speed_15min` is simulator ground truth (denoising evaluation only).
