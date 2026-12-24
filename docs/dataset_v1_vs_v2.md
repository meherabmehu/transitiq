# Dataset V1 vs V2

| item | value |
|---|---|
| script | `scripts/diagnostics/compare_versions.py` (ablation: `scripts/diagnostics/ablation_experiments.py`) |
| outputs | `datasets/calibration/comparisons/v1_vs_v2.{csv,json}`, `datasets/calibration/comparisons/charts/cmp_01..12_*.png`, `datasets/calibration/experiments/ablation.csv` |
| V1 | `datasets/synthetic/` (Phase 1 dataset, unchanged; checksums in `datasets/manifests/v1_baseline_manifest.json`) |
| V2 | `datasets/synthetic/v2/` (`python scripts/prepare_data.py --version v2 --seed 42`) |

Both datasets are SIMULATED. They use the same road network (517 edges, 53.97 km), seed 42, incident schedule, rain,
demand events and observation masks. DhaTraX values are OBSERVED, from 3 signalized camera approaches on 3 single days.
They are a reference for one kind of road, not ground truth for the 517 simulated roads.

## 1. What changed between V1 and V2

| component | V1 | V2 |
|---|---|---|
| traffic engine | `queue_model.py`: per-interval spatial queue. An edge's outflow is capped by downstream space, and vehicles stuck for 15 min are deleted (`gridlock_release`) | `queue_model_v2.py`: path-based spatial queue with 10 s substeps, ring-buffer running time, junction connectors (< 25 m) passed in the same substep, no deletion (stuck vehicles are forced forward after 3 min) |
| intersections | none (capacity factor only) | fixed-time signals on OSM-tagged and inferred junctions (cycle 240 s, one approach per phase, equal split, random offsets); Webster uniform delay plus queue delay |
| travel time | density-scaled running time + queue ÷ outflow; ignores the time vehicles spend held between substeps | Little's law on the occupancy actually carried, decomposed exactly into running + signal + queue delay |
| demand | 130,000 trips/day base | 65,000 trips/day base (calibrated; see `docs/calibration_report.md`) |
| labels | `congestion_level` 0–3 from the observed speed ratio | `congestion_class` (free / light / moderate / heavy / severe / closed / unknown) for both observed and true speed; V1 `congestion_level` kept |
| ground truth | none stored separately | `true_speed_kph`, `true_travel_time_sec`, `true_congestion_class`, delay components (never used as features) |
| new features | | `observation_age_intervals`, `control_type_code`, `is_junction_connector`; `capacity_vph` is the V2 capacity |

## 2. Ablation: where V1's congestion came from (controlled weekday, seed 42)

| variant | demand | network space-mean speed 07–19 (km/h) | reported median speed 07–19 (km/h) | unfinished at 24:00 | origin wait (veh·h) |
|---|---|---|---|---|---|
| A: V1 engine | 0.5× | 13.3 | 36.3 | 267 | 0 |
| A: V1 engine | 1.0× | 8.6 | 34.1 | 567 | 12,812 |
| B: V2 engine, V1 capacities, no signals | 0.5× | 33.1 | 31.2 | 113 | 0 |
| B: V2 engine, V1 capacities, no signals | 1.0× | 32.4 | 31.0 | 224 | 0.75 |
| C: V2 engine, V2 capacities, no signals | 1.0× | 33.0 | 31.2 | 224 | 0 |
| D: V2 full (signals, cycle 240 s) | 0.5× | 18.2 | 27.6 | 176 | 0 |
| D: V2 full (signals, cycle 240 s) | 1.0× | 0.8 | 18.5 | 79,038 | 384,623 |

Reading:

- **A vs B.** With the same capacities and the same demand, replacing the V1 engine by the V2 engine moves the network
  space-mean speed from 8.6 to 32.4 km/h at 1.0× demand. V1's low network speed, its origin backlog and its gridlock
  deletions were caused by the engine (the 30 s update with the holding time ignored, see `docs/audits/gridlock_root_cause.md`),
  not by the capacities or the demand. V1's reported sensor speed (34 km/h) never reflected that movement.
- **B vs C.** Changing the capacities makes no measurable difference without signals: the network is far below capacity.
- **C vs D.** Signal control is what creates congestion in V2. At V1's demand (1.0×), the signalized network gridlocks
  (79,038 unfinished trips). This is why the calibrated V2 demand is 0.5×.

## 3. Thirty-day datasets

| metric | V1 | V2 | note |
|---|---|---|---|
| historical records | 4,466,880 × 37 | 4,466,880 × 49 | 517 roads × 30 days × 288 intervals |
| trips generated (30 days) | 3,633,673 | 1,816,967 | V2 base demand is half of V1 |
| completed trips | 3,628,602 | 1,815,938 | |
| unfinished at end | 539 | 152 | |
| completed trips per day (mean) | 120,953 | 60,531 | |
| vehicles deleted by gridlock rule | 2,217 (127 intervals) | 0 | |
| origin backlog max / total | 5,881 veh / 372,643 veh·h | 30 veh / 81 veh·h | |
| days not recovered by midnight (load ≥ 1 % of daily trips) | 8 of 30 | 0 of 30 | |
| recovery after 19:00, median | 212.5 min | 127.5 min | |
| sensor speed mean / median | 33.4 / 34.2 km/h | 26.7 / 29.7 km/h | simulated sensor layer, all roads, equal weight per road-interval |
| sensor speed median, weekday 08–10 / 17–19 / 11–16 | 33.7 / 33.8 / 34.0 km/h | 29.4 / 29.6 / 29.6 km/h | flat in both versions (see §4) |
| network space-mean speed 07–19 (VKT ÷ VHT) | 9.2 km/h | 17.4 km/h | V1's value is an engine artefact (§2) |
| network space-mean speed, weekday 08–10 | 9.5 km/h | 16.8 km/h | |
| DhaTraX-comparable approach speed median | 35.5 km/h | 7.5 km/h | observed: 5.95 km/h |
| DhaTraX-comparable approach flow median | 612 veh/h | 264 veh/h | observed: 1,776 veh/h |
| speed ratio median | 0.995 | 0.965 | |
| edge travel-time index median / P95 | 1.005 / 1.08 | 1.036 / 9.50 | |
| severe share, V1 definition (ratio < 0.3) | 1.8 % | 13.3 % | |
| severe share, V2 definition | | 6.8 % | |
| mean / max queue per road | 1.03 / 306.5 veh | 0.52 / 188.2 veh | |
| standstill road-intervals | not modelled | 49,802 (1.1 %) | all between 05:00 and 24:00 |
| signal / queue delay share of travel time 07–19 | | 29.9 % / 23.1 % | |
| network conservation residual (max) | 2.7 × 10⁻⁸ | 3.9 × 10⁻⁸ | |
| missing speed | 1.56 % | 1.56 % | identical masks (same observation seed) |
| generation runtime (30 days) | 289 s | 905 s | same laptop |
| parquet size (all files) | 287.7 MB | 381.5 MB | |

Charts (all in `datasets/calibration/comparisons/charts/`):

| # | file | content |
|---|---|---|
| 1 | `cmp_01_hourly_speed.png` | hourly median sensor speed and network space-mean speed, V1 vs V2, with the DhaTraX median |
| 2 | `cmp_02_dhatrax_vs_simulated_speed.png` | speed distributions on comparable approaches vs DhaTraX q/k |
| 3 | `cmp_03_congestion_classes.png` | V1 four-level label vs V2 five-class label |
| 4 | `cmp_04_queue_length.png` | queue length distribution |
| 5 | `cmp_05_throughput.png` | generated and completed trips per hour |
| 6 | `cmp_06_peak_heatmap.png` | speed ratio by hour on the 40 busiest roads |
| 7–8 | `cmp_07_demand_vs_speed.png`, `cmp_08_demand_vs_throughput.png` | controlled demand sweeps, V1 vs V2 engine |
| 9 | `cmp_09_gridlock_recovery.png` | network load over 30 days, deletions and standstill per day |
| 10 | `cmp_10_travel_time_distribution.png` | edge travel-time index |
| 11 | `cmp_11_road_utilisation.png` | mean flow ÷ capacity per road |
| 12 | `cmp_12_missing_observations.png` | missing speed by hour |

## 4. Time-of-day behaviour

- **Sensor speed per road is almost flat in both versions.** The weekday 08–10 median differs from the 11–16 median by
  0.2 km/h in both V1 and V2. Most of the 517 roads carry little traffic, so the median road does not see the peak.
- **V2 network space-mean speed has peaks.** It falls from about 20 km/h at night to 15.4 km/h at 10:00 and 12.4 km/h at
  20:00 (`cmp_01`). V1's network speed also dips, but its level is an engine artefact.
- **Signalized approaches in V2 are slow at every hour.** On weekdays, the median true-speed ratio on signalized
  approaches is 0.174 at 00–05, 0.160 at 08–11 and 0.150 at 17–21, although inflow is about 9 times higher at the
  peaks (3.1 vs 28.1 vehicles per 5 min). Signal delay is 41–63 % of travel time on these approaches. This is the
  uniform delay of a fixed-time 240 s signal with one approach per phase, about 90 s per vehicle at any flow.
  Unsignalized and midblock roads stay near free flow (ratio 0.89–0.97).
- **Consequence.** In V2, speed varies much more between roads (signal control) than over the day. The leakage audit
  finds Spearman correlations of 0.004 between hour-of-day features and the 15-min speed target, and 0.52–0.55 for the
  static control type and capacity. A forecasting model trained on V2 will learn road identity first.
- **Why it is kept.** DhaTraX covers 07:00–19:00 on three approaches, so it says nothing about night-time signal
  operation. A time-of-day signal plan or a night flashing mode would be an invented parameter. This is listed as an
  open item in `docs/dataset_limitations.md`.

## 5. Congestion classification audit

| | V1 `congestion_level` (observed rows) | V2 `congestion_class` (all rows) | V2, excluding the 180 junction connectors |
|---|---|---|---|
| free | 97.8 % | 67.7 % | 51.3 % |
| light | 0.1 % | 9.7 % | 14.8 % |
| moderate | 0.2 % | 7.8 % | 11.9 % |
| heavy | (no class) | 6.5 % | 9.9 % |
| severe | 1.9 % | 6.8 % | 10.5 % |
| closed | (no class; NaN) | 0.001 % | 0.002 % |
| unknown (missing) | (NaN) | 1.6 % | 1.6 % |

- The V1 label is almost constant (97.8 % free), so it is of little use as a classification target. The V2 classes
  are all populated in train, validation and test, and their shares are stable across the splits (free 68.7–68.9 %,
  severe 6.8–7.0 %).
- Thresholds are unchanged from V1 and are fixed in `config/data_pipeline_v2.yaml` (speed ratio 0.75 / 0.5 / 0.3 / 0.15).
  They were not tuned to balance the classes.
- Junction connectors (edges under 25 m, with zero storage) are always "free" by construction. The class shares
  without them are given above.
- The observed class agrees with the true class on most labelled rows. The exact agreement is in
  `datasets/validation/v2/traffic_validation.json`. Differences come from the sensor noise.

## 6. Sensor noise and missing data audit

- Both versions draw the observation layer from the same seed. The missing-data masks are identical: 67,221 random
  missing rows, 2,340 sensor-outage rows and 52 closed-road rows (1.56 % of speeds missing; `cmp_12`).
- Sensor speed is the true speed × (1 + N(0, CV)), clipped to [0.5, 1.1 × free-flow]. This produces observed travel
  times below free-flow time on 1,156,157 V2 rows (1,889,389 in V1). That is a property of the noise model, not an
  error, and the V2 ground-truth travel time is never below free-flow time (validated).
- V2 adds `observation_age_intervals` (intervals since the last valid reading). The validator recomputes it from the
  sensor mask. On closed roads, `data_quality_flag` reads `road_closed` even when the sensor is also missing, so the
  sensor mask (`queue_length_vehicles` is NaN) is the reliable missingness indicator. One such row exists.
- Observed queue and true queue differ only by rounding (max 0.005 vehicles). The queue sensor is therefore
  unrealistically exact. This is documented, and the queue feature is treated as privileged information in the
  leakage audit.

## 7. Recommendation

V2 is recommended for Phase 2 development, with the limitations listed in `docs/dataset_limitations.md`. V1 stays
reproducible and is still the default of `prepare_data.py`.

Evidence for V2:

- It conserves vehicles without deleting any (V1 deleted 2,217).
- It recovers every night (V1 did not recover on 8 of 30 days).
- Its travel times are consistent with the vehicles it carries.
- It matches the DhaTraX approach speed far better (7.5 vs 5.95 km/h; V1 35.5).
- Its congestion classes are populated.

The remaining gaps:

- Approach flows are 15 % of the observed level (264 vs 1,776 veh/h).
- Congestion on signalized approaches does not vary with the time of day.
- Demand is half of V1's.

These are calibration and model-structure limits. They are not correctness defects in the generated data, and every V2
validation check passes (`datasets/validation/v2/quality_report.md`).
