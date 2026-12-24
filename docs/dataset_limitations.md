# Dataset limitations (V1, V2 and V2.1)

All three datasets are **synthetic**. They are produced by a queue-based traffic simulator on a real OpenStreetMap road network,
with estimated attributes and synthetic demand. They are not measurements of Dhaka traffic, and no result obtained on them
should be reported as one.

## 1. Observed data available for calibration

| limitation | consequence |
|---|---|
| The only open, machine-readable traffic measurements are DhaTraX: 3 signalized approaches on 3 single days in April 2026 | calibration constrains the typical congested signalized approach only; midblock, secondary, night, weekend and incident conditions are not calibrated |
| DhaTraX camera locations are not published | no site can be matched to a simulated edge; the comparison is between distributions |
| No independent observations exist | there is no holdout test of realism; leave-one-site-out checks reuse the same sample |
| DhaTraX `calibration_validated = false` | camera measurement error is unknown |
| DHUTS signal timings date from 2010 and cover 2 intersections | the selected 240 s cycle was chosen by calibration within a literature-informed range (120–240 s); it is not an observed timing |

## 2. Network and attributes

- Free-flow speeds are class defaults for 514 of 517 edges. Lane counts are imputed for 22 % of edges. All capacities are
  estimated.
- Signal locations: 22 controlled approaches at 9 junctions carry OSM signal tags. A further 51 approaches at 21 junctions are
  **inferred** "potentially signalized" from topology; 18 of those 21 junctions have no OSM signal node within 30 m, and 6
  junctions near an OSM signal are not controlled in the model (`docs/audits/final_data_quality_audit.md` §2).
- Signal timings (cycle, splits, offsets) are assumptions: equal split, random fixed offsets, no coordination and no actuation.
- Turn restrictions are mapped from OSM in Phase 1.6, but OSM has only 25 restriction relations in the area, and only 1 maps to
  the simulated network; 6 alternative paths (all generator candidate paths) use a prohibited movement and are flagged. Lane-level connectivity,
  turning-movement capacity and pedestrian phases are not modelled.
- The simulation window is a small cut-out (about 4 km across, 54 km of directed roads). Gateway zones stand in for the rest of
  the city. Closures on some corridors disconnect zone pairs, which would not happen in the full network.

## 3. Traffic model

- The engine is a fluid (non-integer) spatial queue with 5-minute reporting and 10 s substeps. There are no individual
  vehicles, lanes, overtaking or car-following.
- Mixed traffic is represented by an average vehicle of about 1 PCU. Motorcycles, CNGs, buses and rickshaws are not modelled
  separately, so class-specific speeds, lane sharing and non-lane-based discharge are absent.
- Lane-based saturation flow probably understates non-lane-based discharge on wide approaches. This is the main suspected
  cause of the flow gap in §5.
- V2 stuck-vehicle forcing pushes vehicles into full edges after 3 minutes instead of deleting them. Temporary storage
  exceedance stands for box blocking. It is a modelling device, not observed behaviour.
- Results are sensitive to the timestep: the 10 s substep is within about 7 % of 5 s; 30 s is up to 47 % off
  (`docs/final_calibration_report.md` §5).
- Reported travel times use Little's law per interval: within 1 % of FIFO cohort times in steady state, but +14 % while a
  queue grows and −6 % while it recovers (`docs/final_calibration_report.md` §6).
- Near the network's capacity limit the system is bistable. A few percent more demand can switch a day from congested-but-
  recovering to persistent gridlock. Single runs near that limit are therefore sensitive to seeds and parameters.

## 4. Demand

- OD demand is synthetic. Zone weights are OSM points-of-interest proxies and the temporal profiles are assumptions. No OD
  survey, mobile-phone or ticketing data are used.
- The V2 demand level is a calibration parameter. It was chosen jointly with the signal and capacity parameters. It is not a
  measured trip count, and other combinations of demand and capacity fit the reference about equally well (non-identifiability).
- Route choice is a logit over at most 4 precomputed candidate paths per OD pair, with a habitual share. It is not a dynamic
  user equilibrium.

## 5. Calibration gaps that remain (V2)

- **Flow level.** At signalized trunk/primary approaches the simulated flows are well below the DhaTraX flows of about
  1,776 veh/h at about 6 km/h. Matching DhaTraX flows inside the simulator would need much more throughput per approach than
  lane-based saturation flow with g/C ≈ 0.2 allows. The speed level was matched; the flow level was not. See
  `docs/calibration_report.md`.
- **Time-of-day pattern on signalized approaches.** Fixed-time signals give about 90 s of uniform delay per vehicle at any
  flow. On weekdays the median true-speed ratio on signalized approaches is 0.17 at 00–05 and 0.15–0.16 at the peaks,
  although inflow is about 9 times higher at the peaks. The low daytime approach speed is therefore matched mostly by
  signal delay at low flow, where the real data shows high flow with queues. Night-time signal operation is unobserved
  (DhaTraX covers 07–19), so no time-of-day signal plan was invented (`docs/dataset_v1_vs_v2.md` §4).
- **Demand level.** V2 demand is half of V1's (65,000 vs 130,000 base trips/day). At V1's demand the signalized network
  gridlocks (79,038 unfinished trips in a controlled weekday). The absolute trip numbers are not a measured quantity.
- Spot speeds (the 11.4 km/h median) are not simulated and should not be compared with simulated speeds.

### V2.1 (Phase 1.6)

- V2.1 adds **assumed** time-of-day signal cycles (90 s at night, 150 s transitions, 240 s from 07:00 to 21:00). No Dhaka
  signal plan was available. Night speeds on controlled approaches are now about twice the peak speeds, but this comes from
  the assumed plan, not from observed night traffic (DhaTraX covers 07–19 only).
- **Daytime variation is still weak**: on a typical road the peak and midday speeds are almost equal (median ratio 1.00 on
  controlled and 0.998 on other roads). Hour of day explains 3.5 % of the within-road variance overall
  (`docs/audits/temporal_variation_audit.md`).
- The flow gap is unchanged: comparable approaches carry about 15 % of the DhaTraX flow, because the synthetic OD demand
  routes only 10 % of the network inflow through them (`docs/audits/traffic_flow_audit.md`).
- Demand stays at 0.5 × V1: between 0.50 and 0.55 × the network is stable, at 0.60 its speed halves, from 0.70 it gridlocks.
- **Signal-cycle aliasing** (found in the Phase 1.6 ML readiness check): the 240 s and 90 s fixed-time cycles do not divide
  the 300 s reporting interval, so each 5-minute mean contains a periodic share of red time (in the day the speed change is
  1.06 km/h after 20 min against about 2.0 km/h after 5, 10 or 15 min). Signal phases repeat at the same clock time every
  day, which makes same-slot historical baselines unusually strong. Synthetic short-horizon accuracy is therefore
  optimistic (`docs/ml/ml_dataset_readiness.md` §4).

## 6. Sensor and label layer

- Missingness is MCAR (1.5 % random readings plus outages of 30 min-2 h on 1 % of road-days). It does not depend on congestion, weather or camera position.
- `queue_length_vehicles` is the noise-free simulator queue: privileged information (`docs/audits/feature_leakage_audit.md`).
- Junction connectors (edges under 25 m) always report free-flow speed by construction. Their congestion class carries no
  information. Use `is_junction_connector` to exclude them from evaluation.
- Congestion classes are threshold labels of the speed ratio. The thresholds follow common practice and are not calibrated
  against a Dhaka congestion definition.

## 7. Rain, incidents and events

- Rain is a synthetic network-wide intensity series. Its capacity and speed multipliers come from HCM-type weather factors, not
  from Dhaka observations.
- Incidents are sampled from assumed rates and durations. No Dhaka incident log was available.

## 8. Supplementary, derived and scenario data (Phase 1.6)

- Hospitals, clinics, police and fire stations come from OSM: they are volunteer-mapped and not verified on the ground. No
  bed, capacity or service information exists in the data; `emergency_service_status` is the unverified OSM `emergency` tag.
  Only 90 of 250 hospitals are reachable on the simulated network within the snapping limits.
- Emergency vehicle profiles (access, size, priority) are simulation assumptions, not Dhaka operating rules. Emergency requests
  are synthetic; no real dispatch data was used.
- Weather from Open-Meteo is a reanalysis-based grid value for one point, not a station measurement. It is used only for
  scenario rain profiles.
- Historical road dependencies are correlations of slot-adjusted deviations in the training period. They are not causal.
- The network-impact and emergency-probe pilots are data checks on 3 roads and on stored traffic. They are not evaluations of
  any routing or priority strategy.
- Scenario "expected behaviour" entries are hypotheses. No scenario has measured strategy results.
