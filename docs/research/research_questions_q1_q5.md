# Research questions Q1–Q5: answers with evidence

**Every number here is a simulation result.** The runs use the synthetic V2.1 network and demand in the aggregate fluid queue engine (`scripts/generation/queue_model_v2.py`). Nothing here is a Dhaka measurement. Simulated flow is about 15 % below DhaTraX (11–18 % per site), and the daytime peak is weak. The protocol is in `docs/research/phase2b_scientific_evaluation.md` and the commands are in `experiments/phase2b/README.md`. Sources:

* `experiments/phase2b/results/summary_by_variant.csv`: mean and sd over seeds;
* `paired_differences.csv`: paired difference with a bootstrap 95 % CI over seeds;
* `q4_pareto.csv`, `q5_prediction_error.csv`, `network_impact_pairs_results.csv`, `emergency_results.csv`.

The confidence intervals are coarse. The main comparison has 5 seeds (42–46) and the other families have 3 (42–44). "Base" is the canonical engine: logit plus habitual route choice for everybody. Unless stated otherwise, strategies apply to 50 % of every OD pair's demand (adoption 0.5). TSTT is total system travel time in vehicle-hours from 07:00 to 13:00, including drain-down.

## Q1. Can individually shortest routes worsen network performance?

**Yes, in this model.** Strategy A sends adopters along the shortest-length route. It is the only strategy that is worse than doing nothing:

| Scenario | A − base TSTT (veh·h), 95 % CI | % | A − B TSTT (veh·h), 95 % CI | Seeds where A is better |
|---|---|---|---|---|
| S02 | +268.2 [227.4, 312.0] | +5.9 % | +463.2 [377.4, 548.9] | 0 / 5 |
| S06 | +269.8 [228.1, 313.5] | +6.0 % | +464.7 [379.5, 550.0] | 0 / 5 |
| S07 | +258.0 [216.7, 300.3] | +5.8 % | +439.8 [355.2, 526.0] | 0 / 5 |

At 100 % adoption the gap widens: A is +916.8 veh·h (+21.4 %) worse than B on S02 and +919.3 veh·h on S06, over 3 seeds.

A also concentrates load. On S02, overloaded road time rises from 24.4 edge·h (base) to 29.2 edge·h (A), against 21.2 for B. Secondary congestion averages 1.2 newly overloaded edges for A and 0.2 for B. The realised share of trips with more than 15 % detour is 8.6 % for A and 4.1 % for B.

Individually fastest routing on current times (B) improves on the base by 4.3 % TSTT (S02: −194.9 veh·h, CI [−245.7, −142.4], 5 of 5 seeds). So the harm comes from ignoring congestion, not from individual routing as such. In this engine, at canonical demand, "selfish" fastest-route choice did not produce a Braess-type loss.

## Q2. How does the system respond to unusual traffic patterns?

| Condition | Evidence | Result |
|---|---|---|
| Major accident (S06, capacity × 0.24 for 98 min) | `main` family | B −4.3 %, E −5.0 % TSTT vs base; the ranking is the same as S02 |
| Complete closure (S07, 158 min) | `main` family | B −4.1 %, E −4.8 % vs base. Closed edges are never assigned, and no vehicle is deleted (maximum conservation residual over all 450 runs: 1.3e-10) |
| Demand stress 1.1× / 1.2× (S02) | `stress` family, 3 seeds | F vs base −5.9 % at 1.1× and −7.8 % at 1.2×. F vs B −1.3 % at 1.1× and −0.3 % at 1.2×: coordination gains shrink as the network saturates |
| Stale information, 1 / 3 / 6 intervals (S06) | `delay` family | B worsens by +14.4 / +39.1 / +66.7 veh·h vs fresh information; E/F by +1.1 / +12.0 / +47.7. E stays ahead of B at every delay |
| Forecast-error profiles (S06, 100 % adoption) | `q5real` family, 84 rows | jitter residuals: C +141.7 veh·h (+3.3 %); spatially correlated errors +87 veh·h; 20 % missing +13 veh·h; 10-min delay +20 veh·h; ±15 % bias ≈ 0 |
| Signal-timing jitter (prediction) | `ml/evaluation/results/residual_profiles.json` | 15-min MAE 0.811 → 1.386 km/h; 90 % interval coverage 0.904 → 0.743 |
| Sensor failure / missing data (prediction) | `uncertainty_results.json` | 20 % missing: MAE 0.843 km/h, coverage 0.904; observations 10 min late on 30 % of roads: coverage 0.887 |

**Twin comparisons for the other scenarios** (seed 42, adoption 0.5, `experiments/phase2b/hardening/results/scenario_coverage.csv`). These cover heavy rain (S08), waterlogging (S09), demand surge (S10), evening peak (S03), weekend (S04), minor accident (S05), sensor failure (S12), multiple incidents (S19) and post-incident recovery (S20). F lowers TSTT against canonical choice in all of them, by 0.7–4.9 %. The largest gain is the surge, S10: −336.2 veh·h. F beats B in all except the evening peak S03, where it is +0.1 % worse. There is one seed, so no confidence interval. Rain effects in the generator are assumed, not calibrated.

## Q3. What happens when many users choose the same alternative?

**Uncoordinated shortest-length choice overloads; fastest-time choice saturates gracefully; fixed large diversions hurt.**

* **Adoption sweep** (`adoption` family, S02 TSTT vs base, 3 seeds):

  | Adoption | B | E / F |
  |---|---|---|
  | 25 % | −2.5 % | −3.0 % |
  | 75 % | −4.9 % | −5.8 % |
  | 100 % | −5.3 % | −6.5 % |

  The gains flatten above 75 %. Only A gets worse as adoption grows: at 100 %, A's TSTT is 5,186.9 veh·h.
* **Alternative roads of the S06 incident.** Maximum v/c is 0.39–0.41 for every strategy, and overloaded time on alternative edges is 0.0 edge·h. At canonical demand the alternatives had spare capacity, so herding onto them was not observed. Caveat: canonical demand is 0.5 × V1, and v/c ≥ 0.7 gives gridlock in the generator.
* **Fixed-share diversions** (70 matched pairs: 10 source roads × 7 shares, seed 42):

  | Diversion share | Mean ΔTSTT (veh·h) | Median ΔTSTT (veh·h) |
  |---|---|---|
  | 10 % | −37.3 | +9.6 |
  | 50 % | −38.4 | +131.7 |
  | 75 % | +41.3 | +229.9 |
  | 100 % | +147.4 | +328.7 |

  Only 22 of 70 pairs reduce TSTT. One road (`9993222692_6904724173_0`, 100 % diversion) gains −1,660 veh·h, which dominates the mean. The typical outcome, the median, is a loss that grows with the share. This is why the backend assesses a diversion before applying it (`POST /impact/diversions`) and the coordinated strategies split demand in chunks instead of moving it wholesale. An adaptive policy that re-assesses every 15 min whether a 0–50 % diversion saves predicted vehicle-hours (`app.intelligence.diversion.plan_diversion`) was tested on the 10 source roads (seed 42). It improved 4, left 6 unchanged because it chose not to divert, and made none worse; mean ΔTSTT −105.7 veh·h (`experiments/phase2b/hardening/results/diversion_study_summary.csv`).

## Q4. Can multi-objective optimisation improve distribution while keeping fairness?

**Partly. The trade-off is very flat in this model, and fairness can only be measured as travel-time detour.**

`q4_pareto.csv` covers S02 and S06 at 100 % adoption over 3 seeds.

* **Externality weight w** (0 = own loaded time, 1 = marginal or system cost) changes TSTT by at most 3.3 veh·h: 4,220.2 at w = 0 versus 4,216.9–4,218.3 for w = 0.5–1 on S02.
* **Fairness cap ε of strategy F** (0–0.5) changes TSTT by at most 3.6 veh·h. The predicted detour violation is 0 % by construction.
* **Fairness fallback.** The share of OD pairs with no route other than the fastest falls from 100 % at ε = 0 to 18.9 % at ε = 0.5.
* **Realised violations.** The realised share of adopters with more than 15 % detour is about 1.8 % for C/E/F. The cap holds on predicted times, but forecast error breaks it slightly in practice.
* **Pareto front.** Only B (lowest detour, 0 %) and C (lowest TSTT) are Pareto-efficient on (TSTT, P95 detour). The Gini of extra time is 0.91–1.00 across variants: a few trips carry most of the extra time.

**Coordination itself (D vs B) brings no measurable benefit:** S02 −0.35 veh·h, CI [−1.45, 0.75]; S06 −0.64, CI [−1.65, 0.53]. The gain of E/F comes from prediction (E − D: −34.1 veh·h, CI [−37.3, −30.9], S02). F is identical to E in every main run, so the cap never binds at ε = 0.15. This is a recorded negative result for hypothesis H1.

There are no socioeconomic, mode or equity attributes in the data. "Fairness" therefore means bounded travel-time detour only.

## Q5. How do prediction errors affect routing quality?

**The value of prediction survives moderate error and turns negative between σ = 0.2 and 0.3.** `q5_prediction_error.csv` gives TSTT saving vs the same strategy without prediction (C vs B, E/F vs D), 100 % adoption, 3 seeds:

| σ (multiplicative error) | C, S02 (veh·h, 95 % CI) | E, S02 (veh·h, 95 % CI) | Prediction MAE (s per edge) |
|---|---|---|---|
| 0.0 | +55.2 [37.0, 69.5] | +54.6 [44.7, 66.1] | 3.40 |
| 0.1 | +46.8 [17.6, 65.8] | +48.8 [34.3, 58.4] | 3.95 |
| 0.2 | +64.6 [40.2, 81.9] | +62.2 [49.4, 70.1] | 4.98 |
| 0.3 | −38.7 [−75.0, −13.6] | −24.6 [−47.9, −11.6] | 6.16 |

S06 gives the same picture: at σ = 0.3, C is −37.7 and E is −22.1.

The rise at σ = 0.2 is not monotone. It is within three-seed noise and should not be read as "noise helps". The coordinated strategy (E) loses less than C at σ = 0.3.

With realistic residual profiles (q5real, S06, 3 seeds), jitter-type errors raise C's TSTT by 3.3 %. A conservative fallback that widens the uncertainty penalty recovers the loss: E with jitter plus fallback has 4,269.5 veh·h, against 4,306.2 for E canonical (−0.8 %). However, the fallback changes the penalty as well as the error, and the CI from 3 seeds is coarse.

For the served model, the jitter condition is the material risk. The drift monitor flags 72.4 % of jitter-test rows, against 0 % on canonical test rows, so the degraded-mode flag in the API would be raised in that case.

## Limits that apply to all five answers

* Synthetic V2.1 demand at 0.5 × V1. Signal timings are assumed. There is no independent holdout.
* An aggregate fluid queue model, not vehicle trajectories. Six generator candidate routes use a prohibited turn; they are kept only for non-adopters.
* 3–5 seeds per comparison. No result claims global optimality.
* The online predictor used by C/E/F in the experiments is the same-slot historical profile with a current/historical ratio correction, not the served XGBoost model.
