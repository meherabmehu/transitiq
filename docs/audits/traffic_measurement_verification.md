# Traffic measurement verification (DhaTraX, Issues 01 and 10)

This audit checks what the DhaTraX numbers measure before they are compared with the simulation. Provenance (record, files, checksums, dates): [../research/dhatrax_provenance.md](../research/dhatrax_provenance.md). Earlier comparable-measure analysis: [dhatrax_verification.md](dhatrax_verification.md). Machine-readable result: `datasets/calibration/dhatrax_measurement_verification.json`, produced by `scripts/diagnostics/phase16_data_audits.py`.

Selection: `combined_traffic_5min.csv`, complete 5-minute intervals, interval start 07:00-18:55 local time, all three sites pooled: **386 intervals** (BM 110, BS 144, INT 132).

## 1. What each measure is

| Measure | Definition in the dataset | Comparable with the simulation? |
|---|---|---|
| Flow | vehicles of all classes crossing the counting line of **one approach (one direction, all lanes)** per hour: count × 3600 / observed seconds. Checked: the stored flow equals this formula for every selected interval | yes, with an **approach** of the simulation, not a lane or a single edge where an approach has parallel edges |
| Density | mean number of tracked vehicles inside the measurement zone (moving and stopped) / zone length | yes, with occupancy / length |
| Space-mean speed | q / k per interval (Edie-type generalised definition over the zone) | **yes**: the simulation's travel-time-based speed is a space-mean speed |
| Spot speed | per-vehicle speed over a 1 s window at the counting line, time-mean, queued vehicles excluded | **no**: it leaves out stopped vehicles, so it overstates the speed of a signalized approach |

## 2. Daytime values (07-19)

| Statistic | Value |
|---|---|
| Space-mean speed, median of interval q/k | **5.95 km/h** |
| Space-mean speed, pooled Σq / Σk | 6.01 km/h |
| Spot speed, median of interval medians | 11.40 km/h (not comparable) |
| Flow, median (IQR) | **1,776 veh/h** (1,407-2,205) |
| PCU flow, median | 1,914 pcu/h |

Per site:

| Site | Intervals | Space-mean speed (km/h) | Spot speed (km/h) | Flow (veh/h) | Observed zone width (m) | Lane equivalents at 3.0-3.5 m | Flow per lane equivalent (veh/h) |
|---|---|---|---|---|---|---|---|
| BM | 110 | 6.28 | 7.85 | 2,488 | 10.8 | 3.08-3.59 | 692-808 |
| BS | 144 | 5.20 | 17.22 | 1,776 | 8.0 | 2.28-2.66 | 667-778 |
| INT | 132 | 6.91 | 10.95 | 1,512 | 10.1 | 2.89-3.38 | 448-522 |

The 1,776 veh/h reference is the **whole-approach** flow of 2.3-3.6 lane equivalents of mixed traffic. Per lane equivalent it is 450-810 veh/h.

## 3. Counting checks

| Check | Result | Interpretation |
|---|---|---|
| Unique counting: does any track cross the line more than once? | 0 of 69,083 crossing events | no double counting of a track |
| Near-simultaneous crossings (< 0.2 s after the previous crossing at the same site) | 13,841 (20.0 %) | expected for vehicles side by side in parallel lanes and for platoons released at green. A Poisson stream at 0.5-0.7 veh/s would give 9.5-13 %; signal platoons raise this. A tracker identity switch (one vehicle with two ids) cannot be excluded from the published aggregates |
| Vehicle classes | all classes counted, including motorcycles and CNG auto-rickshaws (28-36 % cars and microbuses, 27-34 % motorcycles, 15-27 % CNG) | the simulation's average vehicle is closer to one PCU; motorcycles inflate the vehicle count relative to PCUs (1,776 veh/h against 1,914 pcu/h) |
| Five-minute to hourly conversion | count × 3600 / observed seconds of the interval | incomplete intervals excluded |
| Direction | one approach, one direction | simulated comparable edges are directed, so the comparison is per direction |
| Measurement boundary | a counting line inside a camera zone of the approach, upstream of the stop line | comparable with the flow through the controlled simulated edge |

## 4. Validity of the flow comparison

The V2 comparison used the median flow of comparable simulated edges (264 veh/h) against 1,776 veh/h. The checks above show that the gap is partly a **definition mismatch** and partly a **real model difference**:

* **Definition**: DhaTraX counts a 2.3-3.6 lane-equivalent approach in vehicles of mixed classes (motorcycles included). Per lane equivalent the observed range is 450-810 veh/h. The simulation counts average vehicles on directed edges.
* **Capacity is not the main cause**: the 41 comparable simulated edges (signal-controlled trunk/primary and their links, at least 40 m) have 2-6 lanes (12 with 2, 17 with 3, 10 with 4, 2 with 6), saturation flow 1,800 veh/h per lane, green ratio 0.23-0.48 (0.23 under the 240 s, 4-phase plan) and a median approach capacity of 1,680 veh/h (maximum 3,673). 73 % of them have a capacity below the observed 1,776 veh/h, so capacity alone would cap a few of them, but not at 15 %.
* **Demand is the cause**: the simulated comparable edges carry a median of 267 veh/h (88 veh/h per lane; the busiest one 672 veh/h), about 16 % of their median capacity. Only 10.4 % of all edge inflow in the network passes through them. They are slow (median 7.5 km/h) because of fixed-time signal delay at low volume: with a 240 s cycle and a green share of 0.23, an arriving vehicle waits on average about 70 s even with no queue. The observed approaches reach similar speeds at six times the volume. So the speed match of V2 comes from long red times, not from congestion.
* **Location**: the three DhaTraX sites are among Dhaka's busiest junctions. The comparable simulated edges include every signal-controlled trunk/primary approach of at least 40 m in the study area, many of which carry little demand in the synthetic OD model.

A matched comparison therefore uses (a) flow per lane on comparable edges, against 450-810 veh/h per lane equivalent, and (b) the flow of the busiest comparable approaches, rather than the median of all of them. Both are reported in [traffic_flow_audit.md](traffic_flow_audit.md). The simulated traffic is **not** changed to force agreement with an incomparable number.

## 5. Independent holdout (Issue 10)

No independent, openly licensed Dhaka traffic count or speed source for the study area was found in Phase 1, 1.5 or 1.6 (searches documented in [../research/final_research_review.md](../research/final_research_review.md) and [../dataset_sources.md](../dataset_sources.md)). DhaTraX itself has 3 approaches, each on one day. **No defensible independent holdout exists.** The substitute is a leave-one-site-out sensitivity analysis: the calibration score is recomputed with each site removed, to see whether the selected configuration depends on one site. It is a robustness check, not an independent validation. Results: [../final_calibration_report.md](../final_calibration_report.md).
