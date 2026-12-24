# Evaluation and Research Experiment Design

**No experiment results exist yet.** Every number in this file is a design parameter or a **target**, never a measured outcome.

## 1. Primary research question

Can coordinated predictive route recommendations reduce **total network travel time** while limiting **additional travel time for individual travellers**?

Hypotheses:
* H1: Strategy F (predictive, coordinated, with fairness constraints) has lower total system travel time (TSTT) than strategies B and C under peak, accident and closure scenarios.
* H2: The P95 realised individual detour under F stays ≤ 15 %.
* H3 (Q1, Braess-type): on some corridor pairs, the shortest or fastest route yields higher TSTT than a longer alternative assignment.
* H4 (Q5): the advantage of E over D (the value of prediction) shrinks as prediction error grows. The break-even error level is reported.
* H5 (Q3): when many users share an alternative, uncoordinated rerouting (C) overloads it, while D, E and F spread load.
* H6: the fairness constraint (F against E) costs at most a small share of the TSTT gain. The size of that share is measured, not assumed.

## 2. Strategies

Strategy letters follow the Phase 1.6 brief. Phase 1 used D for the full TransitIQ strategy and E for the ablation; those are now F and D.

| Id | Strategy | Edge cost | Prediction | Coordination | Fairness cap |
|---|---|---|---|---|---|
| A | Shortest distance | length | no | no | no |
| B | Current fastest travel time | latest observed travel time | no | no | no |
| C | Predicted fastest travel time | time-dependent predicted travel time | yes | no | no |
| D | Coordinated routing without prediction | current marginal cost with anticipated load | no | yes | no |
| E | Predictive coordinated routing | predicted marginal cost with anticipated load | yes | yes | no |
| F | **TransitIQ**: predictive coordinated routing with fairness constraints | as E, subject to ETA ≤ (1 + ε) ETA_fastest | yes | yes | yes |

Comparisons: C against B and E against D isolate the value of **prediction**; D against B and E against C isolate the value of **coordination**; F against E is the **cost of fairness**.

Emergency strategies are compared separately, on the requests in `datasets/supplementary/emergency_requests.parquet` and the pairs in `datasets/scenarios/emergency_priority_pairs.parquet`:

| Id | Strategy | Description |
|---|---|---|
| E1 | Normal routing | The emergency vehicle takes the route a normal vehicle would (strategy B cost) |
| E2 | Emergency-aware routing | Route on current (or predicted) travel times, restricted to the road access profile of the vehicle class in `emergency_vehicle_profiles.json` (fire service: trunk to tertiary roads only). The profiles are simulation assumptions, not Dhaka operating rules |
| E3 | Simulated signal-priority corridor | E2 plus simulated green extension or early green at the signal approaches on the route (`datasets/derived/signal_approaches.parquet`). This needs an **active** simulation, because priority changes the delay of the cross streets. No real signal is controlled |

The Phase 1.6 passive probe (`datasets/scenarios/pilots/emergency_probe_pilot.parquet`) only reads stored V2.1 traffic. It gives a normal route, a congestion-aware route and an **upper bound** for signal priority (signal delay removed). It is a data check, not an E3 result. See [research/emergency_priority_methodology.md](research/emergency_priority_methodology.md).

## 3. Experimental protocol

* Paired design: for each (scenario, seed), all strategies use identical network, demand draws (same Poisson realisation, pre-generated), incidents, weather and initial state.
* Loader: the independent dynamic queue model (`scripts/generation/queue_model.py`, refactored). Strategies receive observations only (with delay or noise per scenario).
* Adoption: the compliant share follows the strategy; the remainder uses the baseline logit route choice (S11 varies 0-100 %).
* Seeds: at least 5 per scenario (42-46) where runtime allows; 3 is the minimum.
* Horizon: 06:00-12:00 for AM scenarios and 15:00-21:00 for PM, plus a demand **drain-down** (no new trips) of up to 60 min so that all trips finish. Warm-up 06:00-07:00 is excluded from metrics but simulated.
* **Unfinished trips**: trips still in the network or waiting at the end of drain-down are counted with their elapsed time plus a penalty equal to their remaining free-flow time. They are reported separately (avoids survivorship bias). Diverted trips (closures / gridlock release) are reported as a separate metric and excluded from travel-time averages only with explicit disclosure.

## 4. Scenario matrix

| Scenario | A | B | C | D | E | F | Notes |
|---|---|---|---|---|---|---|---|
| S01 normal | x | x | x | x | x | x | Control |
| S02 morning peak, S03 evening peak | x | x | x | x | x | x | |
| S04 accident, S05 closure | x | x | x | x | x | x | Q3 overload test on alternatives |
| S06 heavy rain | | x | x | | x | x | |
| S07 demand surge | | x | x | x | x | x | |
| S08 missing observations | | x | x | | x | x | Prediction robustness |
| S09 delayed information {0, 1, 3, 6 intervals} | | x | x | x | x | x | |
| S10 prediction error {0, 10, 20, 30 %} | | | x | | x | x | Q5 |
| S11 adoption {0, 25, 50, 75, 100 %} | | | | x | x | x | Non-linearity |
| S12 emergency vehicle | | | | | | | E1, E2, E3 |

This is the Phase 1 matrix with the new letters. The final scenario list S01-S20 is in [scenario_catalog.md](scenario_catalog.md) and `datasets/scenarios/scenario_catalog.json`; the catalog lists the strategies for every scenario.

## 5. Metrics

| Metric | Definition | Unit |
|---|---|---|
| TSTT | Σ over trips of realised travel time (incl. unfinished penalty) | veh·h |
| Mean / median / P95 travel time | Over trips with an origin in the evaluation window | min |
| Total waiting time | Σ origin waiting + queue time | veh·h |
| Max / mean queue | Over edges and intervals | veh |
| Completed / unfinished / diverted trips | Counts | trips |
| Throughput | Completed trips per hour | veh/h |
| Total distance | Σ trip lengths | veh·km |
| Overloaded road duration | Σ edge-intervals with v/c > 0.9 or queue > 50 % storage | edge·h |
| Realised individual detour | (realised TT under the strategy) / (TT of the fastest route at decision time, re-simulated in the same run) - 1 | % |
| Fairness violations | Share of trips with predicted detour > ε; share with realised detour > ε | % |
| Gini of detours | Inequality of detour burden | - |
| Prediction MAE / RMSE / R² | Speed at h = 5/15/30 min, by road type, peak vs off-peak, incident vs normal | km/h |
| Congestion F1 | Macro-F1 of the 4-level congestion class at +15 min | - |
| Route latency | Time per POST /api/routes | ms (P50/P95) |
| API P95 under load | Locust: 50 concurrent users, 10 requests/s for 5 min (documented workload) | ms |
| CPU / memory | psutil sampling during experiments | % / MB |

Improvement (%) = (Baseline - Proposed) / Baseline x 100. It is reported with the mean ± standard deviation across seeds and a paired bootstrap 95 % CI.

## 6. Prediction evaluation (Phase 4)

* Splits from `datasets/synthetic/split_manifest.json`: train days 1-21, validation 22-25, test 26-30, 30-min gaps.
* Models: historical average (`speed_hist_same_slot`), persistence, linear regression, random forest, XGBoost.
* Ablations: without lags / without neighbours / without incident / without weather / without capacity features.
* **Because 97.8 % of observations are free-flowing, metrics are reported overall *and* on the congested subset** (current or target congestion level ≥ 1) and around incident onsets. Otherwise trivially good overall MAE could hide poor congestion prediction.
* Out-of-distribution test: scenarios S04-S07 run with unseen seeds.

## 7. Engineering targets (not results)

| Target | Value |
|---|---|
| Mean travel time reduction (F vs B, peaks) | 10-20 % |
| Queue length reduction | 15-25 % |
| Forecast | XGBoost beats persistence and historical average on the congested subset at h = 15 min |
| Detour | Predicted detour ≤ 15 % for F (hard cap); realised P95 reported |
| API latency | P95 < 500 ms under the documented workload |
| Closures | 0 new assignments through closed edges |

These targets may not be met. The final report will show the measured values whatever they are.

## 8. Final metric set (Phase 1.6)

**Planned metrics, not measured results.** Phase 1.6 produced the datasets and matched inputs for these comparisons. No routing strategy has been implemented or run. The only measured values so far are dataset statistics, prediction baselines (persistence, same-slot history, road average) in `datasets/validation/v2_1/baseline_metrics.json`, and two data pilots (network impact and emergency probe), each labelled as a pilot.

| Group | Metric | Definition |
|---|---|---|
| Network | Total system travel time | Σ trip travel time incl. origin waiting and the unfinished-trip penalty (veh·h) |
| Network | Average travel time, P95 travel time | Over trips departing in the evaluation window (min) |
| Network | Total waiting time | Origin waiting + queue time (veh·h) |
| Network | Completed trips, unfinished trips | Counts at the end of drain-down |
| Network | Throughput | Completed trips per hour |
| Network | Maximum queue, queue duration | Per edge; duration = edge-intervals with queue > 50 % of storage |
| Network | Road utilization | Flow / capacity per edge and interval |
| Network | Secondary congestion | Edges, other than the treated or incident edge, entering Warning or worse that would not have in the matched control run |
| Network | Recovery time | Minutes from incident clearance (or diversion end) until the network TSTT rate is within 5 % of the control run |
| Fairness | Average additional travel time | Mean of (realised TT - realised TT of that traveller's fastest route) |
| Fairness | P95 detour, maximum detour | Of the realised detour ratio |
| Fairness | Predicted fairness violations | Share of assignments whose predicted detour exceeded ε at decision time |
| Fairness | Realized fairness violations | Share whose realised detour exceeded ε |
| Emergency | Response time | Request time to arrival at the patient (s) |
| Emergency | Arrival time | Arrival at the hospital (s) |
| Emergency | Waiting time | Time the emergency vehicle spent queued or at red (s) |
| Emergency | Additional general traffic delay | TSTT of other traffic minus the matched run without priority (veh·h) |
| Emergency | Network recovery | As above, after the vehicle has passed |
| Emergency | Unserved requests | Requests with no reachable hospital within the time limit |
| Prediction | MAE, RMSE | Speed (km/h) at +5, +15 and +30 min; overall, peak, off-peak, incident, road type |
| Prediction | Precision, recall, F1 | For `congestion_within_15min` and `heavy_onset_within_15min` |
| Prediction | False alerts | Alerts per road-day with no event within the horizon |
| Prediction | Lead time | Minutes between the first correct alert and the onset |
| Prediction | Performance during incidents | All of the above restricted to incident windows |

Matched inputs for every comparison: the same `od_demand` realisation, seed, incident schedule (from `incident_library.parquet`), signal plan, weather profile, sensor-failure profile and adoption assignment (`adoption_profiles.json` uses nested SHA-256 assignment, so a vehicle compliant at 25 % stays compliant at 50 %). Result tables must follow `datasets/scenarios/result_schemas.json`.
