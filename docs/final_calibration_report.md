# Final calibration report (V2.1, Phase 1.6)

This report covers the V2.1 experiments: signal timing (Issue 02), demand (Issue 03), timestep (Issue 08), travel-time validity (Issue 09) and the holdout question (Issue 10). The Phase 1.5 calibration of V2 is in [calibration_report.md](calibration_report.md) and is not repeated.

All runs use the V2 engine (`scripts/generation/queue_model_v2.py`) through `scripts/diagnostics/sim_harness.py`. Experiment code: `scripts/diagnostics/phase16_engine_experiments.py`. Raw results: `datasets/calibration/experiments/phase16_{screen,seeds,demand,timestep}.csv`, `phase16_ttcheck_summary.json`, `phase16_candidate.json`. **All values are simulated**, except the DhaTraX reference.

## 1. Target and score (unchanged from Phase 1.5)

* Reference: DhaTraX space-mean speed and flow, 07:00-18:55, 386 complete 5-min intervals at 3 signalized approaches ([audits/traffic_measurement_verification.md](audits/traffic_measurement_verification.md)).
* Comparable simulated edges: signal-controlled trunk/primary approaches (and their links) of at least 40 m (41 edges), weekday 07-19.
* Score = |Δ median speed| / IQR_speed + |Δ median flow| / IQR_flow + W₁(speed) / IQR_speed, lower is better. The flow term dominates because of the structural flow gap ([audits/traffic_flow_audit.md](audits/traffic_flow_audit.md)).
* Feasibility rule, fixed before any run: at most 1 % of generated trips unfinished at midnight.
* The rule and the score were not changed in Phase 1.6.

## 2. Signal timing experiments (Issue 02)

Phase 1.5 found that the signal-controlled approaches were as slow at night as at the peak: speed ratio (speed / free-flow) median 0.17 at 00-05 h against 0.16 at 08-10 h. The cause is the fixed 240 s, 4-phase plan. With a green share of about 0.23, an arriving vehicle waits about (1 − g/C)² C / 2 ≈ 71 s on average even on an empty road (Webster's uniform delay at zero flow). Real fixed-time controllers usually run shorter cycles off-peak ([research review, signal timing](research/final_research_review.md)).

**Screening** (40 one-day controlled runs, `phase16_screen.csv`). Factors: time-of-day plan (none; night cycle 120, 90 or 60 s; 90 s night plus 180 s midday), split (equal; proportional to saturation flow), saturation-flow scale (1.0; 1.25), demand (0.5; 0.6).

| Factor | Finding |
|---|---|
| Night cycle (N120 / N90 / N60) | Controlled-approach night speed ratio 0.17 → 0.29 / 0.36 / 0.45. Daytime score unchanged (3.186-3.188 at demand 0.5), because the plans change only 21:00-07:00 |
| 180 s midday cycle (N90_M180) | Worse score (3.39 against 3.19): shorter midday cycles raise the simulated speed further above the observed level |
| Saturation-proportional split | Infeasible at saturation scale 1.0 (4.4-5.6 % unfinished at demand 0.5; 25-28 % at 0.6): the minor approaches lose green and spill back into the major ones |
| Saturation scale 1.25 | Feasible even at demand 0.6, but 2,250 veh/h per lane is above the HCM base saturation flow of about 1,900 pc/h/ln, and no Dhaka measurement supports it. Rejected for lack of evidence, not for its score |

**Selected plan "N90"**: 90 s cycle from 00:00 to 06:00 and from 22:00 to 24:00, 150 s from 06:00 to 07:00 and from 21:00 to 22:00 (transition), and the V2 240 s plan from 07:00 to 21:00. Equal split, saturation scale 1.0. N60 gives a higher night ratio with the same score, but a 60 s cycle for 4 phases leaves about 15 s of green per phase, which is short for pedestrian clearance at wide Dhaka junctions. N90 is the conservative choice; N60 is kept as a sensitivity result. **No Dhaka signal plan was available**, so the plan is an assumption informed by general practice, not an observed timing.

Implementation: `config/data_pipeline_v2_1.yaml` (`time_of_day_plans`); the engine selects the plan for `hour = int(t_sim mod 86400 // 3600)` at the start of each interval. The timing of every approach and hour is written to `datasets/synthetic/v2_1/signal_parameters.parquet`. A test checks that the daytime plan reproduces the V2 timing exactly.

## 3. Multi-seed confirmation

3-day uncontrolled runs, seeds 42, 43, 44 (`phase16_seeds.csv`; mean ± sd over seeds):

| Configuration | Score | Speed median (km/h) | Flow median (veh/h) | Unfinished | Night ratio | AM peak ratio | Network speed 07-19 (km/h) |
|---|---|---|---|---|---|---|---|
| V2 (no plan), demand 0.5 | 3.138 ± 0.022 | 7.51 ± 0.08 | 267 ± 9 | 0.09 % | 0.173 | 0.163 | 17.64 ± 0.66 |
| **N90, demand 0.5 (V2.1)** | **3.138 ± 0.021** | 7.51 ± 0.07 | 266 ± 8 | 0.07 % | **0.359** | 0.163 | 17.63 ± 0.67 |
| N60, demand 0.5 | 3.137 ± 0.020 | 7.51 ± 0.07 | 266 ± 8 | 0.07 % | 0.450 | 0.163 | 17.63 ± 0.67 |
| N90, demand 0.55 | 3.005 ± 0.059 | 7.22 ± 0.23 | 289 ± 7 | 0.07 % | 0.359 | 0.160 | 13.65 ± 2.11 |
| N90, demand 0.60 | 2.720 ± 0.118 | 6.51 ± 0.44 | 307 ± 6 | 0.27 % | 0.355 | 0.153 | 9.20 ± 1.99 |

The seed-to-seed spread of the score (sd 0.02) is larger than the difference between V2 and V2.1 (< 0.001): the time-of-day plan does not change the daytime calibration, as intended.

## 4. Demand sensitivity (Issue 03)

One-day controlled runs at demand multipliers 0.35-1.00 of the V1 level, for V2 and for the V2.1 candidate (`phase16_demand.csv`):

| Demand | Score (V2 / V2.1) | Unfinished (V2 / V2.1) | Network speed 07-19 (km/h) | Edges at standstill (max) | Total queue (veh·h) | Peak throughput (trips/h) |
|---|---|---|---|---|---|---|
| 0.35 | 3.372 / 3.373 | 0.27 / 0.22 % | 19.7 | 0 | 3,376 / 3,106 | 3,344 |
| 0.40 | 3.322 / 3.319 | 0.24 / 0.18 % | 19.5 | 0 | 3,945 / 3,630 | 3,874 |
| 0.45 | 3.276 / 3.275 | 0.29 / 0.21 % | 18.9 | 0 | 4,716 / 4,354 | 4,161 |
| **0.50** | 3.188 / 3.187 | 0.27 / 0.21 % | 18.2 | 1 | 6,013 / 5,587 | 4,672 |
| 0.55 | 3.036 / 3.035 | 0.32 / 0.24 % | 14.2 / 14.1 | 8 | 11,945 / 11,331 | 4,825 |
| 0.60 | 2.822 / 2.821 | **1.39** / 0.63 % | 9.2 / 9.1 | 18 / 17 | 28,055 / 26,840 | 5,179 |
| 0.70 | 2.903 / 2.899 | 12.6 / 11.1 % | 3.9 | 97 / 99 | 96,899 / 94,402 | 5,806 / 5,928 |
| 0.80 | 3.771 / 3.792 | 40.3 / 41.0 % | 1.6 | 192 / 198 | 204,166 / 203,808 | 6,056 |
| 1.00 | 4.689 / 4.683 | 61.1 / 60.9 % | 0.8 | 234 / 246 | 294,736 / 290,096 | 6,658 / 6,731 |

Findings:

* **Maximum stable demand.** Between 0.50 and 0.55. From 0.55 the network speed falls by a quarter and the total queue doubles; at 0.60 the network speed has halved and 17-18 edges stand still at some point, although V2.1 still meets the 1 % rule. From 0.70 the network gridlocks.
* **Throughput ceiling.** Peak throughput grows by 11 % from 0.50 to 0.60 and by 28 % more up to 1.00, while unfinished trips rise from 0.2 % to 61 %: the network is saturated, not artificially blocked. Conservation residuals stay at 0 and no vehicle is deleted, so the oversaturation is physical within the model (queues, spillback), not a deadlock artefact.
* **The score keeps improving up to 0.60** because more demand raises the simulated flow towards the DhaTraX level. Choosing demand by score alone would push the network to the edge of gridlock. That is why demand 0.5 is kept: it is the highest level with a stable network speed, and 0.55 and 0.60 are kept as **stress scenarios** (peak and surge scenarios in the catalog).
* **First saturated corridors** and the boundary admission behaviour come from `datasets/derived/bottlenecks.parquet` (train period) and the per-edge queue of the 0.55-0.60 runs; see [audits/temporal_variation_audit.md](audits/temporal_variation_audit.md).
* The original V1 demand (1.00) is not feasible on the signal-controlled network, and the brief does not require it to be.

## 5. Timestep sensitivity (Issue 08)

One-day controlled runs at internal timesteps of 5, 10, 15 and 30 s (`phase16_timestep.csv`):

| Timestep | Score | Speed median (km/h) | Network speed 07-19 (km/h) | Median / P95 trip time (min) | Total queue (veh·h) | Peak throughput (trips/h) | Unfinished | Conservation residual | Runtime (s) |
|---|---|---|---|---|---|---|---|---|---|
| 5 s | 3.256 | 7.69 | 19.57 | 11.25 / 22.38 | 5,376 | 4,701 | 0.20 % | 0 | 155 |
| **10 s (used)** | 3.187 | 7.54 | 18.23 | 11.91 / 24.71 | 5,587 | 4,671 | 0.21 % | 0 | 85 |
| 15 s | 3.178 | 7.61 | 17.80 | 12.54 / 22.39 | 4,560 | 4,908 | 0.23 % | 0 | 71 |
| 30 s | 2.682 | 6.39 | 13.61 | 16.54 / 27.95 | 4,073 | 4,756 | 0.32 % | 0 | 22 |

(V2.1 candidate. The V2 rows differ by less than 1 % from these and are in the CSV.)

Against the 5 s run, the 10 s run differs by 2 % in the comparable approach speed, 7 % in the network speed, 6 % in the median trip time and 4 % in the total queue. The 30 s run differs by 17 %, 30 %, 47 % and 24 %. **10 s is converged to within about 7 %** at about half the runtime of 5 s; 30 s is not acceptable. Vehicle conservation is exact at every timestep. A fluid model with discrete substeps cannot give zero variation, and 5-7 % is within the uncertainty of the capacity estimates.

## 6. Travel-time validity (Issue 09)

Each edge's reported travel time comes from Little's law (time-averaged occupancy / outflow in the interval, split into running time, signal delay and queue delay). A formula check alone does not prove that it equals the time vehicles actually spend on the edge. So the travel time was measured **independently** from the cumulative inflow and outflow curves of each edge, recorded at every 10 s substep, assuming first-in-first-out order: for 19 vehicle quantiles of the cohort entering in each interval, traversal time = time the cumulative outflow reaches that quantile − time the cumulative inflow reached it. One-day controlled run, seed 42, all non-connector edges, intervals with at least 1 entering vehicle (`phase16_ttcheck_{v2,candidate}.parquet`, `phase16_ttcheck_summary.json`).

Relative difference = (reported − FIFO cohort) / FIFO cohort:

| Subset | V2 rows | V2 median abs. diff | V2.1 rows | V2.1 median abs. diff | V2.1 median signed diff |
|---|---|---|---|---|---|
| All edge-intervals | 82,825 | 1.6 % | 83,001 | 1.7 % | +0.2 % |
| 90th percentile of abs. diff | | 25.7 % | | 20.5 % | |
| Steady state | 64,407 | 1.1 % | 66,977 | 1.2 % | +0.2 % |
| Queue growing (> 2 veh in the interval) | 9,844 | 16.0 % | 8,598 | 14.7 % | **+13.7 %** |
| Queue recovering | 8,574 | 8.3 % | 7,426 | 7.8 % | **−5.8 %** |
| Signal-controlled edges | 17,515 | 20.0 % | 17,634 | 15.0 % | +5.4 % |
| Other edges | 65,310 | 1.0 % | 65,367 | 1.1 % | +0.1 % |
| Low volume (< 3 entering vehicles) | 12,010 | 1.3 % | 11,925 | 1.8 % | |
| Vehicle-weighted mean (reported / FIFO) | | 34.1 / 32.5 s | | 32.9 / 31.5 s | +4.4 % |

Interpretation:

* In steady conditions and on uncontrolled edges, Little's law and the experienced cohort time agree within about 1 %.
* **Transients are biased.** The engine computes tt = (vehicle-seconds on the edge in the interval + prior) / (vehicles leaving + 1), where the prior is the running time plus Webster's d1 on controlled edges and the "+1" pseudo-vehicle stabilises nearly empty edges (`queue_model_v2.py`, lines 529-532). This is exact only in steady state. While a queue grows, fewer vehicles leave than enter, and the ratio overstates the time of the cohort entering in that interval (+14 % in V2.1). While a queue shrinks it understates it (−6 %).
* Signal-controlled edges differ most (median 15 %), because the red/green cycle makes each 5-min interval a transient. The difference is smaller in V2.1 than in V2 (20 %) because night cycles are shorter.
* Over all vehicles, the reported travel time is 4.4 % above the experienced cohort time.
* **Zero discharge, closures and empty periods**: with no vehicle leaving, the formula gives vehicle-seconds + prior (the +1 term) and the result is bounded to [free-flow time, 3,600 s] (`max_edge_travel_time_s`). A closed edge therefore reports up to 3,600 s, and an empty edge reports its prior (close to free flow). Edge-intervals with no entering vehicles have no cohort and are excluded from this check; short 5-min windows with fewer than 3 entering vehicles agree within 1.8 % (median).
* Consequence for later phases: travel times are fit for network-level comparisons (both strategies in a paired comparison have the same bias), but per-vehicle ETAs during queue growth are overstated by about 14 %. Phase 3 should compute route ETAs by following the cohort along the path (the probe method of the emergency pilot), not by summing interval Little's-law values.

## 7. Leave-one-site-out and the holdout question (Issue 10)

No independent, openly licensed Dhaka traffic source exists for the study area ([audits/traffic_measurement_verification.md §5](audits/traffic_measurement_verification.md)), so **there is no real holdout**. The substitute is a leave-one-site-out sensitivity analysis on the three DhaTraX approaches (`leave_one_site_out` in `datasets/calibration/comparisons/v1_v2_v2_1.json`, `python scripts/diagnostics/compare_v1_v2_v21.py`). The configuration is not re-fitted per fold: demand was chosen by network stability (§4), not by score, so the question is whether the agreement and the flow gap depend on one site.

Simulated comparable approaches (41 edges, weekday 07-19, full 30-day datasets): median speed 7.48 km/h, median flow 267 veh/h. Full-data score: V2 3.158, V2.1 3.157.

| Site | Intervals | Observed median speed (km/h) | Observed median flow (veh/h) | Simulated / observed flow | Score without the site (V2 / V2.1) | Score on the site alone (V2 / V2.1) |
|---|---|---|---|---|---|---|
| BM | 110 | 6.28 | 2,488 | 0.107 | 3.714 / 3.713 | 2.936 / 2.935 |
| BS | 144 | 5.20 | 1,776 | 0.150 | 1.978 / 1.977 | 5.855 / 5.853 |
| INT | 132 | 6.91 | 1,512 | 0.177 | 3.944 / 3.943 | 2.474 / 2.474 |

Findings:

* **The flow gap holds at every site.** The simulated median flow is 11-18 % of each site's flow, so the gap is not caused by one unusual camera site.
* **The simulation is faster than every site** by 0.6-2.3 km/h in median speed (each site is 5.2-6.9 km/h).
* **The score level depends strongly on BS.** Removing BS lowers the score from about 3.16 to 1.98; BS alone gives 5.85, because BS has the narrowest speed and flow spread and the score is normalised by the reference IQR. Score values should therefore be compared only on the same reference set.
* V2 and V2.1 behave identically in every fold (differences ≤ 0.002), as expected: they differ only at night, and DhaTraX covers 07-19 h.

This is a robustness check on three approaches observed on one day each, not an external validation. Real-world validity of the calibrated speeds and flows is **not established**.

## 8. Selected configuration

| Parameter | V2 | V2.1 | Evidence |
|---|---|---|---|
| Demand | 0.5 × V1 (65,000 base trips/day) | unchanged | §4 |
| Daytime signal plan (07-21 h) | 240 s, 4 phases, equal split | unchanged | §2, Phase 1.5 |
| Night plan | none | 90 s (22-06 h), 150 s transitions | §2-3 |
| Split | equal | equal | proportional split infeasible |
| Saturation flow | 1,800 veh/h/lane | unchanged | no evidence for 1.25 × |
| Timestep | 10 s | unchanged | §5 |
| Seed | 42 | 42 | |

Full 30-day V2.1 dataset: generated in 2,581 s (with other jobs running) into `datasets/synthetic/v2_1/`; validation in [dataset_v1_v2_v2_1_comparison.md](dataset_v1_v2_v2_1_comparison.md) and `datasets/validation/v2_1/quality_report.md`.

## 9. What calibration cannot fix

* The flow gap: the comparable approaches carry about 15 % of the observed flow at a matching speed, because the speed match comes from red time. Matching the flow would need more demand on those approaches, which the network cannot carry without gridlock elsewhere, or observed signal plans and turning counts that are not available.
* One reference source with 3 approaches on 3 days, with no independent holdout.
* Daytime temporal variation stays weak on most edges, because most edges run near free flow and the controlled approaches are dominated by fixed-time delay.
