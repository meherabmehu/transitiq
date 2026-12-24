# Phase 1 (V1) dataset audit

The audit reads the generated V1 files directly. It does not reuse the Phase 1 validation reports.

- Scripts: `scripts/diagnostics/audit_dataset.py --version v1` and `scripts/diagnostics/leakage_audit.py --version v1`.
- Evidence: `datasets/validation/v1/{schema_report,integrity_report,statistical_summary,leakage_audit}.json`.
- The files are unchanged, as confirmed by `datasets/manifests/v1_baseline_manifest.json` (0 checksum mismatches against the
  Phase 1 manifest).

All values describe SYNTHETIC simulated observations, not measured Dhaka traffic.

## 1. Structural and numerical integrity: passes

| check | result |
|---|---|
| rows | 4,466,880 = 517 roads × 30 days × 288 intervals |
| columns | 37 |
| duplicate (timestamp, road_id) | 0 |
| timestamps | 8,640, all 5 min apart, Asia/Dhaka |
| road ids not in the simulation network | 0 |
| infinite or negative values | 0 |
| OD zone and incident road references | all valid |
| quality flags | ok 4,397,267; missing_random 67,221; sensor_outage 2,340; road_closed 52 |
| nulls | 69,613 speed / travel-time / congestion values (missing + closed); 69,562 counts (missing only) |
| observed speed above 1.1 × free-flow speed | 0 |
| observed travel time below free-flow time | 1,889,389 rows (42 %) |

The 42 % of rows faster than free flow come from the sensor-noise model. The observed speed is the true speed × (1 + N(0, cv)),
capped at 1.1 × the free-flow speed. That is legitimate measurement noise. It also shows the "true" speeds sit almost
exactly at free flow.

## 2. Statistical realism: fails

| measure | V1 value | comment |
|---|---|---|
| median observed speed | 34.2 km/h (p05 24.5, p95 41.0) | DhaTraX daytime median spot speed at three Dhaka approaches is 11.4 km/h; space-mean speed is 6.0 km/h |
| median speed / free-flow ratio | 0.995 (IQR 0.044) | the reported layer is almost always free flow |
| congestion level share | free 97.8 %, light 0.1 %, moderate 0.2 %, severe 1.9 % | there is almost no intermediate congestion |
| hourly median speed | 34.5 km/h at night, 33.9 km/h at the AM/PM peaks | the daily cycle is about 2 % |
| mean speed, peak vs off-peak | 32.9 vs 33.6 km/h | |
| mean speed with vs without an active incident | 33.8 vs 33.4 km/h | incidents have no visible effect on the reported speed |
| mean speed, dry / light rain / heavy rain | 33.5 / 31.6 / 29.9 km/h | the only visible driver is the rain speed multiplier |
| standard deviation of daily mean speed across 30 days | 0.51 km/h | |
| median lag-5 min speed autocorrelation (per road) | 0.17 | speed variation is mostly i.i.d. sensor noise |
| median downstream-neighbour speed correlation | 0.17 | almost no spatial propagation is visible |
| Spearman(v/c, travel-time index) | 0.15 | flow and delay are nearly decoupled |
| persistence predictor 15 min ahead | MAE 1.21 km/h, R² 0.91 | |

The network-level simulation tells a different story (`docs/audits/gridlock_root_cause.md`). With the V1 engine at the
configured demand, the network space-mean speed (VKT / VHT) is 8.6 km/h and vehicles wait 12,812 vehicle-hours a day at their
origins. The reported per-edge speed is 34 km/h. The dataset therefore reports free-flow speeds for a network that the same
simulator shows to be heavily congested. This is the main defect V2 has to fix.

## 3. Feature leakage and target redundancy

See `docs/audits/feature_leakage_audit.md`. In short:

- The V1 feature table has 29 feature columns plus 2 keys, and the target table has 5 targets plus 2 keys.
- `target_travel_time_15min` and `target_congestion_15min` are deterministic functions of `target_speed_15min`.
- The "observed" queue is the simulator's true queue.
- The static `free_flow_speed_kph` alone has a Spearman correlation of 0.958 with the 15-minute speed target.

## 4. Missing-data audit

- Missing values come from two mechanisms: random missingness (1.5 % of readings) and sensor outages of 30 min-2 h on 1 % of road-days.
- Closed roads have null speed but a known count.
- The pattern is MCAR by construction. It is independent of congestion, so it understates the congestion-dependent
  missingness typical of real camera and probe data. This is documented as a limitation, not changed.

## 5. Conclusions

| finding | severity | action in V2 |
|---|---|---|
| The reported speed is decoupled from the simulated dynamics (free flow while the network is congested) | critical | experienced travel time from Little's law on each edge, plus explicit signal delay |
| Timestep-dependent throughput (one edge per substep) and vehicle deletion by the gridlock rule | critical | ring-buffer running time, junction connectors, stuck-vehicle forcing, no deletion |
| Storage multiplier 2.0 and storage floor hid the defect | high | physical storage only, floor = one substep (numerical minimum) |
| Almost no intermediate congestion classes | high | follows from the fixes above; five physical classes plus closed and unknown |
| Derived targets duplicate the speed target | medium | kept for compatibility and documented as derived; five-class target and noise-free evaluation target added |
| Noiseless queue feature | medium | kept for V1 comparability and flagged as privileged information |
| MCAR missingness only | low | documented limitation |
