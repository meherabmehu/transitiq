# Evaluation and Research Experiment Design

**No experiment results exist yet.** Every number in this file is a design parameter or a **target**, never a measured outcome.

## 1. Primary research question

Can coordinated predictive route recommendations reduce **total network travel time** while limiting **additional travel time for individual travellers**?

Hypotheses:
* H1: Strategy D (coordinated, predictive, fair) has lower total system travel time (TSTT) than strategies B and C under peak, accident and closure scenarios.
* H2: The P95 realised individual detour under D stays ≤ 15 %.
* H3 (Q1, Braess-type): on some corridor pairs, the shortest or fastest route yields higher TSTT than a longer alternative assignment.
* H4 (Q5): D's advantage over B shrinks as prediction error grows. The break-even error level is reported.
* H5 (Q3): when many users share an alternative, uncoordinated rerouting (C) overloads it, while D spreads load.

## 2. Strategies

| Id | Strategy | Edge cost | Coordination |
|---|---|---|---|
| A | Shortest distance | length | none |
| B | Current fastest | latest observed travel time | none |
| C | Predicted fastest | time-dependent predicted travel time | none |
| D | **TransitIQ** | predicted marginal cost + fairness cap | yes (anticipated load) |
| E | Ablation: coordinated without prediction | current marginal cost + fairness cap | yes |

D vs E isolates the value of **forecasting**; E vs B isolates the value of **coordination**.

## 3. Experimental protocol

* Paired design: for each (scenario, seed), all strategies use identical network, demand draws (same Poisson realisation, pre-generated), incidents, weather and initial state.
* Loader: the independent dynamic queue model (`scripts/generation/queue_model.py`, refactored). Strategies receive observations only (with delay or noise per scenario).
* Adoption: the compliant share follows the strategy; the remainder uses the baseline logit route choice (S11 varies 0-100 %).
* Seeds: at least 5 per scenario (42-46) where runtime allows; 3 is the minimum.
* Horizon: 06:00-12:00 for AM scenarios and 15:00-21:00 for PM, plus a demand **drain-down** (no new trips) of up to 60 min so that all trips finish. Warm-up 06:00-07:00 is excluded from metrics but simulated.
* **Unfinished trips**: trips still in the network or waiting at the end of drain-down are counted with their elapsed time plus a penalty equal to their remaining free-flow time. They are reported separately (avoids survivorship bias). Diverted trips (closures / gridlock release) are reported as a separate metric and excluded from travel-time averages only with explicit disclosure.

## 4. Scenario matrix

| Scenario | A | B | C | D | E | Notes |
|---|---|---|---|---|---|---|
| S01 normal | x | x | x | x | x | Control |
| S02 morning peak, S03 evening peak | x | x | x | x | x | |
| S04 accident, S05 closure | x | x | x | x | x | Q3 overload test on alternatives |
| S06 heavy rain | | x | x | x | | |
| S07 demand surge | | x | x | x | x | |
| S08 missing observations | | x | x | x | | Prediction robustness |
| S09 delayed information {0, 1, 3, 6 intervals} | | x | x | x | x | |
| S10 prediction error {0, 10, 20, 30 %} | | | x | x | | Q5 |
| S11 adoption {0, 25, 50, 75, 100 %} | | | | x | | Non-linearity |
| S12 emergency vehicle | | x | | x | | Emergency ETA |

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
| Realised individual detour | (realised TT under D) / (TT of the fastest route at decision time, re-simulated in the same run) - 1 | % |
| Fairness violations | Share of D trips with predicted detour > ε; share with realised detour > ε | % |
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
| Mean travel time reduction (D vs B, peaks) | 10-20 % |
| Queue length reduction | 15-25 % |
| Forecast | XGBoost beats persistence and historical average on the congested subset at h = 15 min |
| Detour | Predicted detour ≤ 15 % for D (hard cap); realised P95 reported |
| API latency | P95 < 500 ms under the documented workload |
| Closures | 0 new assignments through closed edges |

These targets may not be met. The final report will show the measured values whatever they are.
