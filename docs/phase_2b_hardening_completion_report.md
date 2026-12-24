# Phase 2B hardening and gap-closure report

**Status as of 25 December 2026 (Asia/Dhaka).** Backend only; frontend development remains on hold. Every traffic number is a **simulation result** on synthetic V2.1 data (aggregate fluid queue engine `scripts/generation/queue_model_v2.py`) unless a line says otherwise. Engineering targets and measured results are kept apart: only measured values appear in tables, and each names its source file.

## A. Executive summary

The hardening workstream closed most of the gaps identified after the first Phase 2B pass. It is deliberately honest where results are negative.

* **Prediction.** The served XGBoost model keeps a 15-min MAE of 0.811 km/h against 0.858 for the same-slot baseline. A 13-set feature ablation found no feature group worth promoting under the pre-set rule. Conformal 90 % intervals cover 0.904 on canonical test data but only 0.743 under signal-timing jitter (Issue 13). The new drift monitor flags 72.4 % of jitter rows and 0 % of canonical rows, so the API marks those predictions as unreliable instead of silently serving them.
* **Congestion onset.** A dedicated classifier reaches onset F1 0.661, against 0.302 for the thresholded regression and 0.063 for persistence. Forecast-driven alerts catch 97.1 % of onsets, against 50.8 % from observed state only, at 0.108 vs 0.030 false alerts per road-day.
* **Routing.** No served route uses a prohibited movement. The 6 illegal generator paths are replaced by legal k-shortest alternatives in an operational derivative dataset. All 16 unresolved OSM relations are shown to be unable to affect the subnetwork, and 0 access-restricted edges exist on it. The served time-dependent ETA has −0.2 % bias and 92.3 % band coverage against the simulator; its bias is −2.9 % while queues grow, against +14 % for the raw formula measured in Phase 1.6.
* **Network optimisation.**
  * Predicted fastest routing (C, E, F) cuts TSTT by about 5 % vs the canonical choice model on S02, S06 and S07 (5 seeds).
  * Shortest-length routing (A) makes the network about 6 % worse.
  * Coordination without prediction (D vs B) is **not significant**.
  * Fixed-share diversions usually hurt: the median ΔTSTT is positive for every share.
  * An adaptive assess-before-divert policy avoids that harm. On 10 source roads it improves 4 and leaves 6 unchanged (it chooses not to divert), with a mean of −105.7 veh·h.
* **Emergency.** Hospital selection is an exact one-to-many network search, verified against brute force. Simulated signal priority (E3) cuts the median emergency trip by 55.5 s over E2 on the 42 requests reachable by all methods, at +65.3 veh·h for general traffic.
* **Digital twin.** Paired lockstep baseline-vs-treatment comparisons are now exposed at `/twin/...` (they had been implemented but not mounted), including emergency probes.
* **Reliability.** A persistence race in the comparison queue was fixed: the result is now on disk before the state turns `completed`.

**Recommendation: CONDITIONAL GO** (section X).

## B. Original weaknesses and gaps

| # | Weakness (from Phases 1.6–2B) | Classification after hardening | Evidence |
|---|---|---|---|
| W1 | Flow about 15 % of DhaTraX (11–18 % per site) | Documented but unresolved | data limitation; `docs/dataset_limitations.md` |
| W2 | Weak daytime peak | Documented but unresolved | as W1 |
| W3 | Demand thresholds: 0.5–0.55 × V1 stable, 0.6 degrades, ≥ 0.7 gridlock | Documented; stress-tested | `stress` family at 1.1× and 1.2× canonical demand (section I) |
| W4 | ETA bias +14 % while queues grow, −6 % while they clear, +4.4 % overall (raw formula) | Improved with evidence | served ETA: −2.9 % growing, +2.5 % clearing, −0.2 % overall (section H) |
| W5 | Signal timings assumed | Documented but unresolved | no public Dhaka signal plans |
| W6 | No independent holdout | Documented but unresolved | `docs/research/real_time_traffic_data_availability.md`: no reusable live feed |
| W7 | 6 illegal generator routes | Resolved for every served and adopting route; canonical data unchanged (mitigated) | `docs/routing_restrictions_audit.md`, `datasets/operational/v2_1/` |
| W8 | 16 unresolved OSM turn relations | Resolved with evidence | 13 outside the subnetwork, 2 not simple turns, 1 implied by one-way direction |
| W9 | Emergency reachability 1,463 reachable / 151 with detour / 386 unreachable | Documented; unreachable cases reported, never invented | `GET /emergency/dataset`; selection tests |
| W10 | Issue 13: signal-cycle aliasing under jitter | Mitigated | drift monitor, degraded and uncertainty flags, conservative routing fallback; retraining on jitter is experimental only (section E) |
| W11 | Interval undercoverage on incident rows (0.81) | Improved with evidence (not served) | CQR quantile model 0.882, at wider intervals (section G) |
| W12 | Headline onset F1 0.993 inflated by persistent states | Resolved with evidence | onset-subset F1 reported instead (section F) |
| W13 | Coordination benefit (H1) unproven | Documented negative result | D vs B not significant (section I) |
| W14 | Diversion pairs mostly worsen TSTT | Mitigated with evidence | root cause found (alternative-only roads, recovery). The adaptive assess-before-divert policy is never worse on 10 roads, mean −105.7 veh·h (section I) |
| W15 | Twin comparisons not reachable over the API | Resolved with evidence | `/twin` router mounted, service registered, tests (section K) |
| W16 | Comparison result not yet on disk when state shows `completed` (race) | Resolved with evidence | `test_bounded_queue_retention_and_cancel` |
| W17 | Scenario coverage: S03–S05, S08–S10, S12, S19, S20 not evaluated | Improved (one seed) | `docs/scenario_capability_matrix.md`, section K |
| W18 | VDF (cost-model) sensitivity | Deferred with justification | runs defined but not executed; BPR fit to V2.1 is documented |
| W19 | Production-scale performance | Documented but unresolved | single-process local load test only (section O) |

## C. Workstream completion status

| Workstream | Status | Main paths |
|---|---|---|
| Prediction improvement, ablation, residual profiles | Complete | `ml/evaluation/ablation.py`, `residual_profiles.py`, `results/ablation_results.json`, `results/residual_profiles.json`, `results/audit_importance.json` |
| Issue 13 augmentation (mixed canonical and jitter training) | Script present, **not run** | `ml/evaluation/augmentation.py`; jitter-only retraining evidence in `robustness_retrain.json` |
| Onset classification | Complete (Phase 2B results; event-level script added) | `ml/evaluation/classification_onset.py`, `onset.py`, `results/classification_onset.json` |
| Uncertainty and calibration | Complete | `ml/evaluation/uncertainty.py`, `results/uncertainty_results.json` |
| Dataset integrity guards | Complete | `ml/guard.py`, `scripts/common.py`, `tests/test_canonical_integrity.py`, `backend/tests/test_ml_guard.py` |
| Routing restrictions and ETA | Complete | `backend/app/routing/graph.py`, `backend/scripts/routing_audit.py`, `eta_evaluation.py`, `backend/docs/results/` |
| Network optimisation and diversion root cause | Complete (diversion study seed 42) | `backend/app/intelligence/`, `experiments/phase2b/`, `experiments/phase2b/hardening/` |
| Multi-objective and fairness | Complete | `experiments/phase2b/results/q4_pareto.csv` |
| Paired digital twin and scenarios | Complete | `backend/app/services/twin_compare.py`, `backend/app/api/routes/twin.py`, `docs/scenario_capability_matrix.md` |
| Emergency hospital selection and active E3 | Complete | `backend/app/services/emergency.py`, `experiments/phase2b/emergency.py` |
| Demand analytics | Complete | `backend/app/services/analytics.py` (corridors, directional, utilisation, incident impact, CSV exports) |
| Security, reliability, bounded caches | Complete | backend test suite; column-union day cache in `backend/app/data/context.py` |
| Load test (1/10/50/100, WebSocket, jobs) | Complete | `backend/scripts/load_test.py`, `backend/docs/results/load_test.json`, `docs/phase2b_performance_report.md` |
| Docker audit | Build and data-backed smoke check passed on 24 Dec 2026; not re-run after the final commits | `Dockerfile`, `.dockerignore` |
| Frontend contracts | Complete | `docs/frontend_integration/` (`openapi.json` with 77 paths, 36 real example responses) |
| Frontend | On hold | — |

## D. Prediction model improvements

Served model `pred-v2.1-2026.12.24` (XGBoost, chronological split). Test MAE, canonical V2.1 data, from `ml/evaluation/results/residual_profiles.json` and `robustness_retrain.json`:

| Horizon | XGBoost MAE (km/h) | Mean bias | Same-slot baseline | Persistence |
|---|---|---|---|---|
| 5 min | 0.793 | +0.011 | 0.858 | 1.818 |
| 15 min | 0.811 | +0.012 | 0.858 | 1.666 |
| 30 min | 0.821 | +0.016 | 0.858 | 1.776 |

**Feature ablation** (`ablation_results.json`): 13 feature sets, 294,000 training rows, validation days, 15 min.
* The served 30 features give 0.830 km/h on canonical data and 1.403 on jitter.
* Dropping the same-slot history worsens canonical MAE to 0.936.
* Current dynamics alone give 0.985.
* Adding all 13 new features gives 0.829 canonical but 1.414 jitter.
* Promotion rule: canonical MAE must improve by ≥ 0.005 km/h and jitter MAE must not worsen by more than 0.005. **No group met it**, so the served feature set is unchanged.

Permutation importance (`audit_importance.json`): current dynamics (+7.7 km/h MAE when permuted) and same-slot history (+3.4) dominate at 15 min. Calendar features add 0.03, and neighbour features add less than 0.01.

## E. Signal-cycle aliasing and robustness (Issue 13)

| Condition, 15 min | MAE (km/h) | 90 % coverage | Source |
|---|---|---|---|
| Canonical test | 0.811 | 0.904 | `residual_profiles.json`, `uncertainty_results.json` |
| Jitter test, served model | 1.386 | 0.743 | same |
| Jitter test, model trained on jitter days (experimental, not served) | 1.233 | — | `robustness_retrain.json` |
| Canonical test, the same jitter-trained model | 1.140 | — | same |

Retraining on jitter helps under jitter but costs 0.33 km/h on canonical data, so it is not served. The mixed-training augmentation script (`ml/evaluation/augmentation.py`) was not run in the available time.

The jitter residuals are fatter-tailed (q99 7.2 vs 3.2 km/h) and more spatially correlated between adjacent roads (mean 0.103 vs 0.061).

**Mitigation in the API.** The drift monitor compares recent model error with the validation reference. It flags 72.4 % of jitter-test rows and 0 % on canonical, missing-data and delayed conditions. Flagged predictions carry `uncertainty_reliable: false`. In routing experiments, a conservative fallback recovers the jitter loss (section I and Q5 in `docs/research/research_questions_q1_q5.md`). **Status: mitigated, not resolved.**

## F. Congestion classification and early warning

**Onset subset** (`classification_onset.json`): test rows not yet congested, n = 386,171, 1,275 onsets.

| Score | Precision | Recall | F1 | PR-AUC |
|---|---|---|---|---|
| HGB onset classifier | 0.644 | 0.678 | **0.661** | 0.681 |
| Thresholded 15-min regression | 0.199 | 0.628 | 0.302 | 0.360 |
| Same-slot ratio | 0.175 | 0.677 | 0.279 | 0.345 |
| Persistence | 0.038 | 0.181 | 0.063 | 0.042 |

**Alerts** (`alert_results.json`): 337 roads, 1,685 road-days, 486 onsets.

| Alert source | Onset recall | Median lead | False alerts per road-day | Switches per road-day |
|---|---|---|---|---|
| Observed state only (hysteresis) | 0.508 | 30 min | 0.030 | 0.60 |
| Observed state + forecasts at 5/15/30 min | **0.971** | 30 min | 0.108 | 0.50 |
| Observed state + 15-min forecast | 0.944 | 30 min | 0.100 | 0.76 |

The forecast-driven alerts trade about 3.6 times more false alert episodes for almost double the onset recall. The labels are synthetic.

## G. Prediction uncertainty and calibration

90 % nominal, 15 min (`uncertainty_results.json`). Each cell gives coverage, with mean width in km/h:

| Condition | M1 ratio-group conformal (served) | M2 ratio × road class × incident × stale | M3 conformalised quantile XGBoost |
|---|---|---|---|
| Canonical, all rows | 0.904 (3.46) | 0.904 (3.44) | 0.903 (4.27) |
| Canonical, incident rows | 0.811 | 0.796 | **0.882** |
| Canonical, OOD rows | 0.837 | 0.849 | 0.858 |
| Jitter, all rows | 0.743 | 0.744 | 0.763 |
| Jitter, incident rows | 0.616 | 0.609 | 0.685 |
| 20 % missing | 0.904 | 0.904 | 0.909 |
| 10 min delayed (30 % of roads) | 0.887 | 0.898 | 0.905 |

M3 is better calibrated on incident and delayed rows, but its intervals are 24 % wider. The served M1 intervals stay. Incident, OOD and drift rows are flagged instead (OOD share 1.6 % canonical, 2.3 % jitter). No method reaches nominal coverage under jitter.

## H. Routing correctness and ETA improvements

* **Hard constraints** (`docs/routing_restrictions_audit.md`, `backend/docs/results/routing_audit.json`):
  * 25 OSM turn relations: 1 enforced on the subnetwork, 1 implied by one-way direction, 21 outside it, 2 not simple turns.
  * 80 access rules, 0 on simulated edges. Access rules are matched by road id and checked against a second, independent source: the `access` tag of the processed network.
  * 419 one-way rules applied by direction.
* **Generator paths.** Of the 1,680 canonical candidate paths, 6 (all through the same prohibited turn) are replaced by legal k-shortest routes in `datasets/operational/v2_1/candidate_paths_legal.parquet`. That folder has a manifest with checksums, seed and command. The canonical V2.1 files are unchanged.
* **Emergency hospital selection** is an exact one-to-many edge-based Dijkstra (`RoutingGraph.one_to_many`). It is tested equal to brute force over all hospitals and never worse than the straight-line shortlist (`backend/tests/test_emergency_selection.py`).
* **ETA reliability** (`backend/docs/results/eta_evaluation.json`, 24,000 trips, test days 25–29):

  | Condition | Bias | MAE | Band coverage |
  |---|---|---|---|
  | Overall | −0.2 % | 37.6 s | 92.3 % |
  | Queues growing | −2.9 % | 42.4 s | 84.6 % |
  | Queues clearing | +2.5 % | 50.7 s | 95.3 % |
  | Trips longer than 22.5 min | −2.8 % | 143 s | 88.0 % |

  A per-condition correction trained on train days lowered MAE (36.7 s) but not the bias, so it is not served. Details: `docs/routing_engine_report.md` section 5.

## I. Network optimisation and diversion results

Paired, common random numbers. The baseline is the canonical engine at 0 % adoption, which reproduces `QueueModelV2` exactly. 450 strategy-matrix runs, 0 failed. Maximum conservation residual 1.3e-10. Sources: `experiments/phase2b/results/`, `docs/network_optimization_report.md`.

| Comparison (adoption 0.5, 5 seeds; veh·h, 95 % CI) | S02 | S06 | S07 |
|---|---|---|---|
| A − base | +268.2 (+5.9 %) | +269.8 (+6.0 %) | +258.0 (+5.8 %) |
| B − base | −194.9 (−4.3 %) | −195.0 (−4.3 %) | −181.8 (−4.1 %) |
| E − base | −229.3 (−5.1 %) | −228.9 (−5.0 %) | −213.1 (−4.8 %) |
| D − B (coordination, no prediction) | −0.35 [−1.45, 0.75] | −0.64 [−1.65, 0.53] | −0.18 [−1.14, 0.89] |
| E − D (value of prediction) | −34.1 [−37.3, −30.9] | −33.3 [−37.0, −29.5] | −31.2 [−36.5, −25.3] |
| F − E (fairness cap) | 0.0 | 0.0 | 0.0 |

Stress demand (S02, F vs base): −5.9 % at 1.1× and −7.8 % at 1.2×. Stale information: 6 intervals cost B +66.7 and E +47.7 veh·h.

**Fixed-share diversion** (70 pairs). 22 / 70 improve. The median ΔTSTT rises from +9.6 veh·h at 10 % to +328.7 veh·h at 100 %.

**Root cause and adaptive policy** (`experiments/phase2b/hardening/results/diversion_study_summary.csv`, seed 42, 10 source roads):

| Variant | Cases | Mean ΔTSTT (veh·h) | Median ΔTSTT | Improved / unchanged / worse | Edge veh·h 08–10 | 10–10:30 | 10:30–13 | of which alternative-only roads, 08–10 |
|---|---|---|---|---|---|---|---|---|
| fixed_10 | 10 | -37.3 | +9.6 | 4 / 0 / 6 | -15.9 | -6.6 | -14.7 | +2.7 |
| fixed_20 | 10 | -53.1 | +27.9 | 3 / 0 / 7 | -27.6 | -11.0 | -14.3 | +5.5 |
| fixed_30 | 10 | -59.6 | +61.4 | 3 / 0 / 7 | -37.1 | -15.5 | -7.0 | +8.3 |
| fixed_50 | 10 | -38.4 | +131.7 | 3 / 0 / 7 | -48.4 | -19.2 | +28.3 | +13.8 |
| adaptive_bpr | 10 | -105.7 | +0.0 | 4 / 6 / 0 | -32.4 | -21.8 | -51.2 | +3.3 |
| adaptive_q | 10 | -104.6 | +0.0 | 3 / 4 / 3 | -35.7 | -22.5 | -46.1 | +4.7 |
ΔTSTT is the variant minus the no-diversion reference with the same incident (capacity × 0.3 on the source road, 08:00–10:00), snapshot, demand and seed. Edge veh·h counts vehicle-hours on edges only: TSTT also includes waiting at origins and unfinished trips, so the columns do not add up to ΔTSTT. Maximum conservation residual: 0.0.

* **Root cause.** A fixed share helps on the 3–4 roads where the incident creates a real bottleneck, for example road `9993222692_6904724173_0`: −392 to −1,467 veh·h. It hurts on the 6–7 roads where the incident costs little, because the moved trips take longer routes for no queue saving. The extra load lands on alternative-only roads (+2.7 to +13.8 edge veh·h during the incident, growing with the share). At 50 % the late recovery turns positive as well (+28.3).
* **Adaptive policy.** `app.intelligence.diversion.plan_diversion` re-assesses every 15 min whether diverting a share of 0–50 % saves predicted vehicle-hours.
  * With the pivot BPR cost it **never makes a road worse**: 4 improve, 6 are exactly unchanged, 0 worse. The mean is −105.7 veh·h against −37 to −60 for the fixed shares, and the median is 0.0 against +9.6 to +131.7.
  * An unchanged ΔTSTT of exactly 0.0 means no diversion was applied in any of the 8 decisions on that road.
  * The variant with an added over-saturation queue term is worse on 3 roads (+16 to +67 veh·h). It is not recommended.
* **Limits.** One seed and 10 source roads; the decision log was not stored in this run (fixed in the script for future runs).

## J. Multi-objective optimisation and fairness

`q4_pareto.csv` (S02/S06, 100 % adoption, 3 seeds):
* The externality weight w = 0…1 and the fairness cap ε = 0…0.5 each move TSTT by at most 3.6 veh·h.
* The fairness-fallback share falls from 100 % (ε = 0) to 18.9 % (ε = 0.5).
* The predicted detour violation is 0 %; the realised share above 15 % detour is about 1.8 % (forecast error).
* The Pareto front on (TSTT, P95 detour) is {B, C}.

Fairness means bounded travel-time detour only: no equity attributes exist. Assignment ledger and reroute hysteresis (10 % and 60 s, 300 s cooldown) are tested in the backend suite.

## K. Digital twin and scenario coverage

* **API.** `/twin/comparisons` (create, list, status, time series, synchronized frames, rerun, cancel), `/twin/emergency-probes` and `/twin/scenarios/capabilities` are now mounted. The comparison service is registered in the runtime.
* **Pairing.** Both sides share warm-up snapshot, Poisson demand draws, incidents, signal plans and window, and advance in lockstep in one worker. The same request is deterministic on rerun (`backend/tests/test_twin_compare.py`, 9 tests).
* **Coverage** (`docs/scenario_capability_matrix.md`): 15 scenarios full, 5 partial (S11, S14, S16–S18), 0 unsupported.
* **Previously unevaluated scenarios**, now run through the twin (`experiments/phase2b/hardening/results/scenario_coverage.csv`, seed 42, adoption 0.5):

| Scenario | Pair | State | Baseline TSTT (veh·h) | Treatment TSTT | Δ TSTT | Δ % | Δ P95 trip (min) | Δ overloaded road-h | Runtime (s) |
|---|---|---|---|---|---|---|---|---|---|
| S01 | canonical vs F | completed | 1,993.1 | 1,895.0 | -98.1 | -4.92 | -2.33 | -1.00 | 59.9 |
| S01 | B vs F | completed | 1,912.4 | 1,895.0 | -17.4 | -0.91 | -0.29 | -0.67 | 62.8 |
| S03 | canonical vs F | completed | 3,107.9 | 3,086.5 | -21.3 | -0.69 | -0.14 | -0.67 | 101.6 |
| S03 | B vs F | completed | 3,083.3 | 3,086.5 | +3.2 | +0.10 | -0.24 | -0.33 | 72.7 |
| S04 | canonical vs F | completed | 2,350.9 | 2,312.5 | -38.4 | -1.63 | -0.35 | -1.33 | 51.4 |
| S04 | B vs F | completed | 2,327.2 | 2,312.5 | -14.8 | -0.63 | -0.33 | -0.92 | 35.0 |
| S05 | canonical vs F | completed | 983.7 | 950.6 | -33.1 | -3.36 | -1.06 | -0.58 | 30.2 |
| S05 | B vs F | completed | 957.9 | 950.6 | -7.3 | -0.76 | -0.12 | -0.50 | 39.4 |
| S08 | canonical vs F | completed | 3,294.9 | 3,196.3 | -98.7 | -2.99 | -1.70 | -0.92 | 51.5 |
| S08 | B vs F | completed | 3,214.9 | 3,196.3 | -18.6 | -0.58 | -0.32 | -0.17 | 54.8 |
| S09 | canonical vs F | completed | 5,301.2 | 5,167.8 | -133.4 | -2.52 | -0.72 | -2.75 | 77.0 |
| S09 | B vs F | completed | 5,195.0 | 5,167.8 | -27.2 | -0.52 | -0.16 | -0.83 | 64.6 |
| S10 | canonical vs F | completed | 8,671.5 | 8,335.3 | -336.2 | -3.88 | -6.80 | -5.58 | 46.8 |
| S10 | B vs F | completed | 8,373.8 | 8,335.3 | -38.4 | -0.46 | -1.16 | -1.50 | 50.8 |
| S12 | canonical vs F | completed | 1,937.3 | 1,877.7 | -59.6 | -3.08 | -1.02 | -1.25 | 39.5 |
| S12 | B vs F | completed | 1,892.4 | 1,877.7 | -14.7 | -0.78 | -0.33 | -0.17 | 40.5 |
| S19 | canonical vs F | completed | 1,648.4 | 1,599.5 | -49.0 | -2.97 | -1.00 | -0.83 | 43.8 |
| S19 | B vs F | completed | 1,608.9 | 1,599.5 | -9.5 | -0.59 | -0.20 | -0.08 | 60.7 |
| S20 | canonical vs F | completed | 1,249.4 | 1,219.0 | -30.3 | -2.43 | -0.59 | -0.67 | 71.8 |
| S20 | B vs F | completed | 1,226.9 | 1,219.0 | -7.8 | -0.64 | -0.17 | -0.17 | 32.0 |
Each comparison runs both sides over the scenario's own window (catalog start, duration at least 60 min, plus 60 min drain-down), with 60 min of strategy warm-up. Command: `.venv/Scripts/python.exe -X utf8 experiments/phase2b/hardening/scenario_coverage.py --seeds 42`, 20 comparisons, all completed.

* **F vs canonical choice:** F lowers TSTT in all 10 scenarios (-0.7 % to -4.9 %). The largest absolute gain is the demand surge S10 (−336.2 veh·h) and the smallest the evening peak S03 (−21.3).
* **F vs B:** F is better in 9 of 10 scenarios by 0.5–0.9 %. On the evening peak (S03) it is +3.2 veh·h (+0.1 %) worse: a negative result.
* **Limits.** One seed, so no confidence interval. These are a coverage check, not significance tests. The main 5-seed comparison is in section I.

## L. Emergency routing and active signal priority

60 requests: 57 ambulance and 3 fire service; S16 2, S17 48, S18 10 (`docs/emergency_intelligence_report.md`).
* **Arrivals:** E1 42, E2 44, E3 44. The rest are unreachable under the request's closures or access profile, and are reported as such.
* **Requests reachable by all three methods (42):**
  * median trip E1 158.2 s, E2 158.2 s, E3 83.9 s;
  * E3 is a median 55.5 s faster than E2 and never slower;
  * E2 equals E1 in 36 of 42.
* **Cost to other traffic:** +65.3 veh·h in total (median 0, maximum 43.3 for one request).

Priority is simulated by overriding green windows in the engine. No real signal is controlled.

## M. Demand analysis and analytics

New endpoints:
* `/demand/corridors`, `/demand/directional`;
* `/analytics/utilization` (observed flow / effective capacity);
* `/analytics/incident-impact` (upstream feeder-road speed change; closures report no on-road speed);
* `/evaluation/compare`;
* CSV exports for 7 tables.

Tests: `backend/tests/test_analytics_extended.py` (11). Demand is the synthetic V2.1 OD model.

## N. Dataset integrity and reproducibility

* **Canonical guard.** `scripts/common.py` (`assert_canonical_pairing`, `CanonicalWriteError`) and `ml/guard.py` refuse writes into canonical V1, V2 and V2.1 locations. This followed one incident during Phase 2B: an experiment script overwrote `datasets/validation/v2/traffic_validation.json`. The file was restored from Git and the guard added; 12 integrity tests cover it.
* **Experimental namespaces.** `datasets/synthetic/v2_1_exp_*` folders have their own manifests; the large tables are gitignored and rebuilt by script.
* **No canonical changes.** `git status` shows no changes under `datasets/synthetic/`, `datasets/validation/` or `datasets/processed/`.
* **Reproducibility.** Every experiment has its command, seeds and output path in `experiments/phase2b/README.md` and in each script's docstring.

## O. Security, reliability and performance

* **Security and reliability.**
  * Bearer tokens with roles (admin, traffic operator, emergency operator), per-route role enforcement, first-message WebSocket authentication (close codes 4401/4403/4408), rate limiting, body-size and timeout middleware.
  * Bounded job queues: impact 4 pending / 200 kept, twin 4 queued / 20 kept.
  * Bounded caches; ordered shutdown (broadcaster → subscriptions → sockets → services → database).
  * Degradation instead of failure: an unmigrated database leaves the traffic state working without live incidents.
* **Docker.** `docker build -t transitiq-backend:phase2b .` succeeded with CPU-only XGBoost 3.5.0. With V2.1 data mounted and `TRANSITIQ_DB_AUTO_MIGRATE=true`: checksum verification passed, migrations reached `0002`, readiness returned 200, and all 14 services were available. This was recorded on 24 Dec 2026 before the final commits; the twin router added afterwards was not re-verified in Docker.
* **Load test** (`backend/docs/results/load_test.json`, details in `docs/phase2b_performance_report.md`):

| Concurrency | Throughput (req/s) | P50 (ms) | P95 (ms) | P99 (ms) | Timeouts | Illegal routes | Server CPU (cores) |
|---|---|---|---|---|---|---|---|
| 1 | 3.38 | 133.8 | 1,053.5 | 1,581.2 | 0 | 0 | 0.89 |
| 10 | 13.86 | 511.1 | 1,802.4 | 2,219.6 | 0 | 0 | 0.97 |
| 50 | 16.27 | 2,912.4 | 4,284.7 | 5,063.8 | 0 | 0 | 1.02 |
| 100 | 8.43 | 10,911.6 | 16,493.2 | 16,710.5 | 0 | 0 | 0.73 |

300 requests per level, one uvicorn worker, rate limiter disabled, on a shared 8-core laptop. Dedicated WebSocket phase: 90 clients, 0 connect errors, at least 16 frames each (15 expected), delivery delay P95 325.8 ms.

**Negative result.** The single process saturates at about one CPU core. Throughput peaks near 16 req/s at concurrency 50 and falls to 8.4 req/s at 100, where P50 latency is 10.9 s. There were no timeouts or illegal routes. A first attempt the same day stopped when the server process exited before concurrency 50 completed; the cause was not captured. The script now logs server output to a file and records such a level as failed. Throughput at concurrency 1 differed about 7× between the two runs, so these figures describe this machine only. Multiple workers and horizontal scaling were not tested.

## P. Complete test results

Final run, 25 Dec 2026, on the committed tree:

| Suite | Command | Result |
|---|---|---|
| Backend | `cd backend && ../.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` | **359 passed**, 0 failed, 212.4 s |
| Repository (dataset integrity, canonical guards, generators) | `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider tests` | **81 passed**, 0 failed |
| Total | | **440 passed, 0 failed** |

Tests added or changed in hardening:
* `backend/tests/test_twin_compare.py`: 9 tests, including route permissions for `/twin/emergency-probes` (401 without a token, 403 for a traffic operator, 422 for invalid bodies) and bounded queue retention and cancel.
* `test_routing_hardening.py`, `test_emergency_selection.py`: restricted movements, closures, exact hospital selection.
* `test_ml_guard.py`, `tests/test_canonical_integrity.py`: canonical write guards and checksums.
* `test_analytics_extended.py`, `test_phase2b_integration.py`, `test_impact_service.py`, `test_intelligence.py`, `test_prediction_service.py`.

No assertion or validation threshold was loosened to obtain a pass. The one failure found during the final review (`test_bounded_queue_retention_and_cancel`) was a real race and was fixed in `twin_compare.py`.

## Q. Competition requirement and feature traceability

`docs/requirements_traceability.md` covers C1–C8, the technical expectations, F1–F10, Q1–Q5 (answered with numbers, see `docs/research/research_questions_q1_q5.md`) and F01–F24. F22–F24 (mixed vehicles, emissions, public transport) are deferred: there is no data for them.

## R. Git commits and repository status

Branch `main`. Commit author for all commits: the repository owner's configured identity; no co-author trailers.

| Commit | Content |
|---|---|
| `4a6b435` | add congestion prediction models, alerts and signal jitter robustness study (last commit pushed before hardening) |
| `49979da` | add network assignment strategies, diversion impact service and paired phase 2b experiments |
| `dcd67d4` | enforce routing restrictions, add exact hospital selection and eta reliability evaluation |
| `42bbba8` | add feature ablation, residual profiles, uncertainty study and canonical write guards |
| `62f9d17` | add paired twin comparisons, demand analytics endpoints and runtime service wiring |
| final docs commit (this report) | hardening studies (diversion, scenario coverage), load test, API contracts, reports and traceability |

This report is part of the final docs commit, so it cannot record that commit's hash or the result of pushing it. The push (`git push origin main`, no force) and the check that `HEAD` equals `origin/main` take place after this commit; run `git log origin/main -1` to see the published state. No history was rewritten.

## S. Before-versus-after metrics

| Area | Before hardening | After hardening | Source |
|---|---|---|---|
| Prediction accuracy (15 min MAE, canonical) | 0.811 km/h | 0.811 km/h (no feature group passed the promotion rule) | `ablation_results.json` |
| Onset detection | headline F1 0.993 (inflated) | onset F1 0.661 vs 0.302 regression | `classification_onset.json` |
| Early warning (onset recall) | 0.508 (observed state) | 0.971 (with forecasts) | `alert_results.json` |
| Uncertainty (incident-row coverage) | 0.811 (M1) | 0.882 with M3, not served; rows flagged | `uncertainty_results.json` |
| Signal-jitter robustness | MAE 1.386, coverage 0.743, silent | same model; drift flag on 72.4 % of jitter rows | `uncertainty_results.json` |
| Routing quality (illegal movements) | 6 generator paths with a prohibited turn | 0 in served or adopting routes | `routing_audit.json` |
| ETA bias while queues grow | +14 % (raw formula, Phase 1.6) | −2.9 % (served time-dependent ETA) | `eta_evaluation.json` |
| Network optimisation (TSTT vs canonical, S02) | not measured | B −4.3 %, E −5.1 %, A +5.9 % | `paired_differences.csv` |
| Diversion policy (10 source roads, seed 42) | fixed 10–50 %: median ΔTSTT +9.6 to +131.7 veh·h, 6–7 of 10 roads worse | adaptive: median 0.0, mean −105.7, 0 of 10 worse | `diversion_study_summary.csv` |
| Fairness | no cap | predicted detour ≤ 15 % by construction; realised about 1.8 % | `q4_pareto.csv` |
| Emergency routing | straight-line hospital shortlist | exact network one-to-many | `test_emergency_selection.py` |
| Signal priority | not simulated | E3 median −55.5 s; +65.3 veh·h for other traffic | `emergency_results.csv` |
| Scenario coverage (evaluated scenarios) | 10 of 20 | 20 of 20 (10 with one-seed twin comparisons) | `docs/scenario_capability_matrix.md` |
| API performance | 60-request smoke at concurrency 1/10 | 300 requests per level at concurrency 1/10/50/100: peak 16.3 req/s at 50, P50 10.9 s at 100; 0 timeouts, 0 illegal routes | `load_test.json` |
| Security and reliability | twin API unreachable; comparison persistence race | mounted and tested; race fixed | `test_twin_compare.py` |

## T. Negative results and failed approaches

1. **Coordination without prediction (D vs B) gives no significant TSTT gain** on S02, S06 or S07. H1 is not supported in this model.
2. **The fairness cap never binds** at ε = 0.15 (F = E in every main run). The fairness benefit cannot be demonstrated at canonical demand.
3. **Fixed-share diversions usually worsen TSTT**: median positive at every share, 22 / 70 improve, and larger shares are worse. The adaptive policy with an added queue term was worse on 3 of 10 roads; only the BPR-cost variant is recommended.
4. **Shortest-length routing (A) is worse than doing nothing** (+5.9 %).
5. **No feature group improved the prediction model** under the promotion rule.
6. **Retraining on jitter** improves jitter MAE but worsens canonical MAE, so it is not served.
7. **No interval method reaches 90 % coverage under jitter** (best: 0.763).
8. **The ETA correction factor** failed its acceptance rule.
9. **Prediction error above σ ≈ 0.3 makes predicted routing worse** than routing on current times (C −38.7 veh·h at σ = 0.3).
10. **Forecast-driven alerts** raise false alert episodes from 0.030 to 0.108 per road-day.
11. **The diversion study's first launch failed** with two workers (OpenBLAS memory allocation). It was rerun single-threaded with one worker. Its decision log was lost to a deep copy, a bug fixed in the script afterwards; the TSTT results are unaffected.
12. **One API process does not scale to 100 concurrent clients**: throughput falls from 16.3 req/s at concurrency 50 to 8.4 req/s at 100, with P50 10.9 s (section O). The first load-test attempt ended when the server process exited; the cause was not captured.

## U. Remaining scientific and engineering limitations

* **Data.** Synthetic traffic only:
  * flow about 15 % of DhaTraX and a weak daytime peak;
  * assumed signal timings and no independent holdout;
  * canonical demand at 0.5 × V1, with 0.6 × V1 degrading and ≥ 0.7 × V1 gridlock.
* **Model.** An aggregate single-class fluid model; no vehicle trajectories or mixed traffic.
* **Statistics.** 3–5 seeds per comparison (coarse CIs). Scenario-coverage comparisons use one seed. The diversion root-cause study uses seed 42 only.
* **Experimental predictor.** The predictor in the routing experiments is the online same-slot profile, not the served XGBoost model.
* **Issue 13** is mitigated (flags and fallback), not resolved.
* **Not run (open gaps):** ML retraining with mixed canonical and jitter data; VDF (cost-model) sensitivity; the 10 % adoption level; demand 0.8 / 1.2 at 50 % adoption.
* **Emergency:** one base day and one seed; priority simulated.
* **Performance:** a single uvicorn process on a shared laptop; process-local rate limiter, bus and WebSocket registry. No horizontal scaling was tested.
* **Docker** was not re-run after the final commits.

## V. Backend readiness and frontend integration readiness

* **Backend.** Ready for a controlled demonstration with explicit synthetic-data labelling. All domains are served by real implementations: the Phase 2A 501 placeholders remain only when the dataset registry is absent.
* **Frontend contract.**
  * `docs/frontend_integration/openapi.json`: 77 paths.
  * `docs/frontend_integration/examples/`: 36 real responses. All are successful except `routes_out_of_coverage`, which is intentionally 422.
  * The integration guide covers the eight pages, WebSocket channels, roles, polling and caching, and the twin comparison flow.
* **Frontend implementation:** not started, on hold.

## W. Remaining competition tasks

1. Frontend (eight pages), once authorised. It must display the synthetic-data, simulated-priority and negative-result labels the API returns.
2. Re-run the Docker build and smoke check on the final commit.
3. **Open gap: ML retraining.** Mixed canonical-plus-jitter training (`ml/evaluation/augmentation.py`) was not run, so Issue 13 has no retrained model that holds canonical accuracy. The served model is unchanged; jitter-only retraining was rejected (canonical MAE +0.33 km/h).
4. **Open gap: cost-model sensitivity.** The VDF (BPR and alternative) sensitivity runs are defined but were not executed, so the strategy rankings in section I are shown for the fitted BPR cost model only.
5. More seeds for the scenario-coverage (one seed) and diversion (seed 42 only) studies, the 10 % adoption level and demand 0.8 / 1.2 at 50 % adoption.
6. Presentation material and the competition disclosures (tools, frameworks, datasets and libraries) recorded in `docs/competition_compliance.md`.

## X. Final recommendation

**CONDITIONAL GO.** The backend is ready for a demonstration and for frontend integration, with these conditions:
* all results are presented as simulations on synthetic V2.1 data;
* the negative results (sections I and T) are shown, not hidden;
* Issue 13 is presented as mitigated, not solved;
* no claim of live Dhaka accuracy, real signal control or production scalability is made.
