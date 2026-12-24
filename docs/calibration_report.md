# V2 calibration report

| item | value |
|---|---|
| scripts | `scripts/diagnostics/calibration_experiments.py` (harness `sim_harness.py`) |
| run log | `datasets/calibration/experiments/calibration_runs.csv` (27 runs) |
| selection | `datasets/calibration/selected/selected_configuration.json` |
| charts | `datasets/calibration/comparisons/charts/calibration_*.png` |

All simulated values are SYNTHETIC. DhaTraX values are OBSERVED, from 3 camera approaches on 3 single days.

## 1. Target and comparable quantities

| | DhaTraX (observed, weekday 07–19, 386 complete 5-min intervals) | simulated counterpart |
|---|---|---|
| speed | space-mean speed q/k: median **5.95 km/h** (IQR 4.58–8.02) | edge experienced speed, length ÷ Little's-law travel time |
| flow | **1,776 veh/h** (IQR 1,407–2,205), all classes, unweighted | edge outflow × 12 |
| where | signalized major-road approaches, zones of 58–89 m | signalized or potentially signalized trunk/primary approaches ≥ 40 m, weekday 07–19, intervals with outflow > 0.5 veh |

The spot-speed value of 11.4 km/h is not used; see `docs/audits/dhatrax_verification.md` §3.

**Score.** The score is |Δ median speed| ÷ IQR_speed + |Δ median flow| ÷ IQR_flow + Wasserstein(speed) ÷ IQR_speed. All three
terms are scaled by the DhaTraX interquartile ranges, and lower is better.

**Feasibility rule** (fixed before the runs): unfinished trips at 24:00 must be no more than 1 % of generated trips, and the
conservation residual must be below 10⁻³. This rejects any configuration that only matches speed by gridlocking the network.

**Parameters.**

| parameter | range tested | evidence |
|---|---|---|
| demand multiplier (× 130,000 trips/day) | 0.40–1.0 | none observed; free parameter |
| signal cycle | 120, 180, 240 s | DHUTS 2010: about 190 s and about 285 s |
| green scale | 0.9–1.25 | slip lanes and free turns, unobserved |
| saturation flow scale | 0.9, 1.1 | ±25 % uncertainty |

## 2. Staged results (controlled weekday, seed 42 unless stated)

| stage | demand | green | sat | cycle | approach speed median (km/h) | approach flow median (veh/h) | busiest approach flow (veh/h) | unfinished | network speed 07–19 (km/h) | P95 trip (min) | score | feasible |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| V1 demand | 1.00 | 1.0 | 1.0 | 180 | 0.7 | 145 | 675 | 60.9 % | 0.8 | 1,139 | 4.66 | no |
| demand | 0.40 | 1.0 | 1.0 | 180 | 8.9 | 218 | 563 | 0.2 % | 21.8 | 19 | 4.01 | yes |
| demand | 0.50 | 1.0 | 1.0 | 180 | 8.3 | 272 | 718 | 0.2 % | 20.5 | 22 | 3.72 | yes |
| demand | 0.55 | 1.0 | 1.0 | 180 | 7.8 | 290 | 758 | 0.3 % | 14.9 | 52 | 3.52 | yes |
| demand | 0.60 | 1.0 | 1.0 | 180 | 7.5 | 303 | 911 | 1.7 % | 9.1 | 161 | 3.36 | **no** |
| demand | 0.65 | 1.0 | 1.0 | 180 | 6.5 | 307 | 980 | 4.5 % | 6.4 | 271 | 2.92 | **no** |
| green | 0.50 | 0.9 | 1.0 | 180 | 7.6 | 273 | 669 | 0.3 % | 17.4 | 36 | 3.42 | yes |
| green | 0.50 | 1.25 | 1.0 | 180 | 10.4 | 287 | 690 | 0.2 % | 23.4 | 17 | 4.82 | yes |
| saturation | 0.50 | 1.0 | 0.9 | 180 | 7.8 | 264 | 682 | 0.3 % | 14.2 | 57 | 3.56 | yes |
| saturation | 0.50 | 1.0 | 1.1 | 180 | 8.6 | 273 | 719 | 0.2 % | 21.5 | 19 | 3.83 | yes |
| cycle | 0.50 | 1.0 | 1.0 | 120 | 13.0 | 291 | 624 | 0.2 % | 24.2 | 16 | 5.85 | yes |
| cycle | 0.50 | 1.0 | 1.0 | **240** | **7.5** | 267 | 672 | 0.3 % | 18.2 | 25 | **3.19** | yes |
| joint | 0.60 | 1.1 | 1.0 | 180 | 9.1 | 335 | 863 | 0.3 % | 19.5 | 30 | 4.07 | yes |
| joint | 0.65 | 1.1 | 1.0 | 180 | 8.5 | 352 | 953 | 0.3 % | 15.6 | 43 | 3.83 | yes |

The full grid, including demand 0.45 and the joint runs at green 1.25, is in `calibration_runs.csv`.

**Seed robustness of the shortlist** (the two feasible configurations with the lowest score):

| configuration | seed 42 | seed 43 | seed 44 | mean (sd) |
|---|---|---|---|---|
| demand 0.5, cycle 240 s | 3.19 | 3.13 | 3.14 | **3.15 (0.03)** |
| demand 0.5, green 0.9, cycle 180 s | 3.42 | 3.36 | 3.38 | 3.39 (0.03) |

## 3. Selected configuration

- **demand multiplier 0.5** (`base_daily_trips = 65,000` for the simulation window), **cycle 240 s**, green scale 1.0,
  saturation flow scale 1.0. These values are written to `config/data_pipeline_v2.yaml`.
- The 240 s cycle lies inside the DHUTS-observed range of 190–285 s. The 120 s cycle is clearly rejected: approach speeds
  reach 13 km/h, more than twice the observed level.
- **3-day uncontrolled check** (incidents, rain and demand variation enabled):
  - unfinished 0.08 %
  - at most 2 standstill edges
  - network speed 16.9 km/h
  - approach speed median 7.5 km/h
  - score 3.14
  - no standstill between 03:00 and 05:00 on any day (the network recovers overnight)
- **Leave-one-site-out:**

| held-out site | score on that site | score on the other two |
|---|---|---|
| BM | 2.92 | 3.69 |
| BS | 5.82 | 1.96 |
| INT | 2.45 | 3.92 |

  - The selected configuration fits BM and INT better than BS.
  - BS has the lowest space-mean speed (5.2 km/h) and the narrowest IQR.
  - These checks reuse the same 386 intervals. They show sensitivity to site choice; they do not validate the model
    independently.

## 4. What the calibration achieved and what it did not

- **Speed level: matched within the observed spread.**
  - The simulated median approach speed is 7.5 km/h (IQR 3.8–12.4) against the observed 5.95 km/h (IQR 4.6–8.0).
  - The simulated distribution is wider than the observed one. It covers lightly loaded approaches and night-adjacent hours
    that the camera sites do not represent.
- **Flow level: not matched.**
  - The simulated median approach flow is 267–277 veh/h. Even the busiest simulated approach reaches only about 670 veh/h
    (median over the day), against the observed median of 1,776 veh/h.
  - The flow term contributes an almost constant ≈ 1.9 to every score, so the selection is driven mainly by speed.
  - Raising demand to close the gap gridlocks the network: 0.6× is already infeasible, and the approach flow only rises to
    about 300 veh/h.
  - Raising capacity (green scale or saturation flow) raises speeds well above the observed level before flows rise much.
  - The likely cause is structural, not a parameter value:
    - lane-based saturation flow with g/C ≈ 0.2 per approach under-represents the throughput of a wide, non-lane-based
      mixed-traffic approach
    - the simulated window carries only the trips assigned to it, whereas camera sites sit on the city's busiest corridors
  - A multi-class, width-based discharge model is the identified next step (`docs/dataset_limitations.md` §5).
- **Non-identifiability.** Demand, cycle, green split and saturation flow trade off against each other. For example,
  "0.5× with 240 s" and "0.5× with green 0.9 at 180 s" give almost the same approach speeds. The selected values are one
  consistent combination, not unique estimates.

## 5. Rejected alternatives

- **Saturation-proportional green split** (`green_split: saturation_proportional`). In an exploratory development run, not
  part of the recorded run set, it gridlocked at a lower demand than the equal split because minor approaches were starved.
  It also has no Dhaka evidence behind it. It is kept as a configuration option but not used and not claimed as a calibration
  result.
- **Storage floor of 2 substeps.** It made results depend on the timestep (`docs/audits/gridlock_root_cause.md` §5). The
  calibration run made with it was stopped and repeated, and none of its results are used.
- **Any configuration that matches speed only through gridlock**, for example 0.65× at green 1.0 (6.5 km/h but 4.5 %
  unfinished). These were excluded by the feasibility rule.

Validation thresholds were not changed, and no DhaTraX data are presented as an independent test.
