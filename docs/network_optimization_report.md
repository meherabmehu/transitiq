# Network optimization report (Phase 2B, Workstream D)

**Simulation results only.** Every number below comes from runs of the synthetic V2.1 network and demand in the aggregate
fluid queue engine (`QueueModelV2`, V2.1 configuration), executed with the commands in `experiments/phase2b/README.md`.
They are not measurements of Dhaka traffic, and no claim of global optimality is made.

## 1. Assignment method

Code: `backend/app/intelligence/` (pure numpy, shared with the online routing service), unit tests
`backend/tests/test_intelligence.py`.

**Edge cost model** (`costs.EdgeCostModel`). BPR volume-delay function `t(v) = t0 (1 + 0.15 (v/c)^4)` with marginal cost
`t + v dt/dv = t0 (1 + 0.15 x 5 (v/c)^4)`; `factor()` / `marginal_factor()` return the multipliers of `t0`. Capacity `c` =
`capacity_v2_vph` of the engine (saturation flow x lanes x green ratio, or the midblock / unsignalised factor), multiplied
by the incident capacity multiplier. Online the router pivots the curve on the observed (or predicted) time:
`t = t_obs + t0 alpha [((v_bg + v_add)/c)^beta - (v_bg/c)^beta]`, so the cost of a route with no added load equals the
strategy's information. Invalid input (NaN, negative, infinite flow) raises `ValueError`; closed edges (mask, capacity 0
or infinite time) get infinite time and marginal cost and are never assigned.

*Was the BPR shape checked against V2.1?* Yes (train days 1-21, no incident, no rain, connectors excluded, 1.93 M
road-intervals). The ground-truth travel-time ratio `tt/tff` is **not** a smooth function of `v/c`: median 1.19 at
v/c <= 0.1, 2.95 at 0.2-0.3, then a plateau of about 5-6 between 0.3 and 3. It is dominated by the fixed-time signal delay
(240 s cycle) and spillback, not by flow on the edge. A least-squares fit `r = a0 (1 + a x^b)` ran into the bound b = 1
(a0 = 2.33, a = 4.65), i.e. no BPR-type curvature. The textbook parameters were therefore kept and a steeper cost model is
run as a sensitivity (section 6).

**Strategies** (`strategies.py`, letters exactly as `docs/evaluation.md` section 2). A/B/C all-or-nothing to the route
with the lowest length / current time / predicted time. D/E/F: the demand of every OD pair in the interval is cut into 10
equal chunks; each chunk goes to the open route with the lowest marginal cost given the anticipated load (background flow
+ all chunks already assigned **for every OD pair** in this interval - this is the coordination). F evaluates the cap at
every chunk with the loaded predicted ETAs: a chunk may only use a route with ETA <= (1 + eps) ETA_fastest, so every
assignment's predicted detour is <= eps by construction; `fairness_fallback` marks OD pairs for which at decision time no
route other than the fastest satisfies the cap. `externality_weight` w scales the `v dt/dv` term (w = 1 marginal/system
cost, w = 0 loaded own time) and is the weight of the multi-objective sweep. `best_route_for_increment` returns the route
the next single request should take given the coordinator's current anticipated load.

**Engine coupling** (`experiments/phase2b/core.py`, `StrategyEngine`). Per 5-min interval the adopted share alpha of each
OD's demand is assigned with the strategy over legal routes, the rest keeps the canonical logit + habitual split.
Observations are the lagged edge travel times (`last_tt`); D/E/F remove the adopters' own load of the previous interval
from the observation before re-assigning them (otherwise their load would be counted twice).

**Online predictor** (C/E/F). Historical same-slot profile of ground-truth edge travel time from the V2.1 weekday train
days, corrected by the current/historical ratio decaying with 0.8 per 5-min step, averaged over the next two intervals,
floored at free-flow time. Error injection for Q5: `pred x max(0.1, 1 + sigma z)`, z ~ N(0,1) per edge and interval from a
stream fixed by (seed, sigma).

**Legal routes and capacity accounting.** Adopters use only legal routes: every consecutive edge pair connected and not a
prohibited movement (`intersection_movements.is_valid_movement = False` or a mapped OSM `no_*` restriction). Of the 1,680
canonical candidate paths, 6 use the prohibited movement and are kept only for non-adopters; 251 legal penalty-method
alternatives were added (1,931 paths; 1,925 legal). Closed edges are never assigned; vehicles are never deleted (the
engine's conservation residual is reported per run).

## 2. Strategy comparison (main family)

S02, S06 and S07; adoption 0.5; 5 seeds (42–46); paired with the canonical engine ("base"). TSTT is in veh·h, 07:00–13:00 with drain-down. Source: `experiments/phase2b/results/paired_differences.csv` (bootstrap 95 % CI over seeds).

| Strategy | S02 vs base | S06 vs base | S07 vs base | Note |
|---|---|---|---|---|
| A (shortest length) | +268.2 (+5.9 %) [227.4, 312.0] | +269.8 (+6.0 %) | +258.0 (+5.8 %) | worse than doing nothing in 15 / 15 seed-scenarios |
| B (current fastest) | −194.9 (−4.3 %) [−245.7, −142.4] | −195.0 (−4.3 %) | −181.8 (−4.1 %) | better in 15 / 15 |
| C (predicted fastest) | −230.4 (−5.1 %) | −230.0 (−5.1 %) | −214.2 (−4.8 %) | C − B: −35.5 [−40.4, −31.4] on S02 |
| D (coordinated, current) | −195.3 (−4.3 %) | −195.6 (−4.3 %) | −181.9 (−4.1 %) | D − B: −0.35 [−1.45, 0.75], not significant |
| E (coordinated, predicted) | −229.3 (−5.1 %) | −228.9 (−5.0 %) | −213.1 (−4.8 %) | E − D: −34.1 [−37.3, −30.9] |
| F (E + fairness cap ε = 0.15) | identical to E | identical to E | identical to E | the cap never binds at this demand |

**Reading.** In this model the measurable gain comes from *prediction* (C vs B, E vs D), not from *coordination* (D vs B, E vs C). Coordination without prediction is a negative result for hypothesis H1. The coordinated strategies do reduce overloaded road time: S02 base 24.4 edge·h, B 21.2, E/F 20.2. Secondary congestion falls from 0.2 newly overloaded edges with B to 0.0 with E/F on S02.

## 3. Adoption and saturation (Q3)

`adoption` family; S02/S06; 25/75/100 % adoption; 3 seeds. TSTT relative to base on S02:

| Adoption | B | D | E / F |
|---|---|---|---|
| 25 % | −2.5 % | −2.5 % | −3.0 % |
| 75 % | −4.9 % | −4.9 % | −5.8 % |
| 100 % | −5.3 % | −5.3 % | −6.5 % |

Gains flatten above 75 %. At 100 % adoption A is +21.4 % worse than B (+916.8 veh·h, CI [720.3, 1063.4]).

On the alternative roads of the S06 incident, maximum v/c stays at 0.39–0.41 in every variant, and overloaded time is 0 edge·h. At canonical demand (0.5 × V1) the alternatives are not saturated by herding.

Stress demand (`stress` family, S02, 3 seeds): F vs base is −5.9 % at 1.1× and −7.8 % at 1.2×. F vs B is −1.3 % at 1.1× but only −0.3 % at 1.2×. Close to the generator's gridlock region (demand ≥ 0.6 × V1 degrades), coordination headroom shrinks.

Stale information (`delay` family, S06): delays of 1 / 3 / 6 intervals cost B +14.4 / +39.1 / +66.7 veh·h and E/F +1.1 / +12.0 / +47.7 veh·h.

## 4. Multi-objective weighting and fairness (Q4)

`q4_pareto.csv`; S02/S06; 100 % adoption; 3 seeds.

* The externality weight w ∈ {0, 0.25, 0.5, 0.75, 1} moves TSTT by at most 3.3 veh·h.
* The fairness cap ε ∈ {0, 0.05, 0.1, 0.15, 0.25, 0.5} moves TSTT by at most 3.6 veh·h.
* The share of OD pairs in fairness fallback falls from 100 % (ε = 0) to 53.9 % (ε = 0.15) and 18.9 % (ε = 0.5).
* The predicted detour violation is 0 % by construction. The realised violation (realised detour > 15 %) is about 1.8 % of adopters, caused by forecast error.
* Only B and C are on the (TSTT, P95 detour) Pareto front.

The trade-off surface is flat because demand at the canonical level leaves few binding conflicts. Fairness covers travel-time detour only: the data contain no equity or mode attributes.

## 5. Diversion of a fixed share (network-impact pairs)

`network_impact_pairs_results.csv`: 70 pairs (10 source roads × 7 shares), seed 42. Each pair is an incident on the source road 08:00–10:00 with a share of the affected trips moved onto the dataset's alternative route, against the same incident without diversion. Results:

* 22 of 70 pairs reduce TSTT.
* The median ΔTSTT rises with the share: +9.6 (10 %), +27.9 (20 %), +61.4 (30 %), +94.7 (40 %), +131.7 (50 %), +229.9 (75 %), +328.7 veh·h (100 %).
* One road (`9993222692_6904724173_0`, 100 %) gains −1,660 veh·h and dominates the means.
* On average the diversion helps during the incident (measurement period mean −35.7 veh·h) and costs more after it (recovery period mean +25.7 veh·h). The decomposition by road category in section 6 tests why.
* The maximum conservation residual is 1.1e-10.

The root-cause decomposition and the assess-before-divert policy are in section 6.

## 6. Diversion root cause, adaptive policy and sensitivity

Study: `experiments/phase2b/hardening/diversion_study.py --workers 1 --seeds 42`. Aggregation: `analyze_diversion.py`, output `experiments/phase2b/hardening/results/diversion_study_summary.csv` / `.json`. Ten source roads, seed 42.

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

The volume-delay sensitivity runs (`--families vdf`, BPR 1.0/4.0 and 2.0/2.0) and the 10 % adoption level are defined in `run_matrix.py` but were **not run**. Their rows in `paired_differences.csv` have `n_seeds = 0`. The BPR-shape check in section 1 is therefore the only evidence on the cost model.
