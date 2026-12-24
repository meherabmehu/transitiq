# Scenario capability matrix (S01–S20)

What the backend can execute for each catalog scenario (`datasets/scenarios/scenario_catalog.json`). The capability columns are generated from `scenario_capabilities()` in `backend/app/services/twin_compare.py`, which also serves them at `GET /api/v1/twin/scenarios/capabilities`. The last column counts the Phase 2B evaluation rows in `experiments/phase2b/results/` (`all_runs.csv`, `network_impact_pairs_results.csv`, `emergency_results.csv`). Everything is simulated on synthetic V2.1 data.

Levels: **full** = the defining behaviour is applied; **partial** = applied in part, with the gap stated; **experimental_only** = the defining behaviour exists only in `experiments/phase2b`.

| Scenario | Name | Level | Live twin applies | Paired comparison applies | Gap | Phase 2B evaluation |
|---|---|---|---|---|---|---|
| S01 | Normal traffic | full | midday profile P03 incl. directional bias 0.5 | yes | – | twin comparison, seed 42: F vs canonical -98.1 veh·h (-4.9 %), F vs B -17.4 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S02 | Morning rush hour | full | morning peak profile P02 | yes | – | strategy matrix on S02: adoption 48, main 35, q4 27, q5 27, stress 30 rows |
| S03 | Evening rush hour | full | evening peak profile P05 | yes | – | twin comparison, seed 42: F vs canonical -21.3 veh·h (-0.7 %), F vs B +3.2 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S04 | Weekend traffic | full | weekend profile P07 (weekend shape x volume factor, Friday calendar, bias 0.5) | yes | signal plans are the weekday fixed-time plans (no weekend plan exists) | twin comparison, seed 42: F vs canonical -38.4 veh·h (-1.6 %), F vs B -14.8 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S05 | Minor accident | full | INC001 capacity 0.55 for 18 min | yes | – | twin comparison, seed 42: F vs canonical -33.1 veh·h (-3.4 %), F vs B -7.3 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S06 | Major accident | full | INC031 capacity 0.24 for 98 min | yes | – | strategy matrix on S06: adoption 48, delay 27, main 35, q4 27, q5 27, q5real 84 rows |
| S07 | Complete road closure | full | INC051 closure for 158 min | yes | – | strategy matrix on S07: main 35 rows |
| S08 | Heavy rain | full | INC096 network-wide capacity 0.86 / speed 0.9 for 209 min | yes | – | twin comparison, seed 42: F vs canonical -98.7 veh·h (-3.0 %), F vs B -18.6 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S09 | Waterlogging | full | INC106 waterlogging capacity 0.5 for 435 min | yes | – | twin comparison, seed 42: F vs canonical -133.4 veh·h (-2.5 %), F vs B -27.2 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S10 | Demand surge | full | extreme peak profile P10 (peaks x1.3) | yes | – | twin comparison, seed 42: F vs canonical -336.2 veh·h (-3.9 %), F vs B -38.4 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S11 | Traffic diversion | partial | DIV001 incident context: closure of the source road 08:00-10:00 | yes (strategy-driven rerouting of the adopting share around the closure) | fixed-percentage diversion plans (diversion_proportion_pct onto named alternative routes) are not imposed in the twin; they are evaluated by the network-impact service / experiments/phase2b/impact.py | 70 diversion pairs (`network_impact_pairs_results.csv`) |
| S12 | Sensor failure | full | demand profile only (no observation consumer in the live twin) | observation layer: 20 % of sensors failed (SF03, fixed seeded set) -> strategies use the historical same-slot profile there; true state unchanged | – | twin comparison, seed 42: F vs canonical -59.6 veh·h (-3.1 %), F vs B -14.7 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S13 | Delayed observations | full | demand profile only | observation layer: readings 1 interval late (SF14); true state unchanged | – | as the S06 `delay` family (stale information 1/3/6 intervals, 27 rows) |
| S14 | Prediction error | partial | demand profile only | multiplicative forecast error prediction_sigma on C/E/F | the catalog's 'persistence baseline errors' has no numeric level: the caller sets sigma; the break-even level needs a sweep of comparisons | as the S02/S06 `q5` sigma sweep (54 rows) and the S06 `q5real` residual profiles (84 rows) |
| S15 | Partial recommendation adoption | full | demand profile only | adoption 0-1 per comparison (levels 0/25/50/75/100 = five comparisons); fluid share instead of hashed trip cohorts (equivalent in a fluid model) | – | as the S02/S06 `adoption` family (25/50/75/100 %, 96 rows) |
| S16 | Emergency vehicle | partial | demand profile only | E1 vs E2 passive probes on one trajectory (POST /twin/emergency-probes) | simulated signal priority (E3) runs only in experiments/phase2b/emergency.py | 2 emergency requests (E1–E3) |
| S17 | Emergency vehicle with accident | partial | demand profile only | as S16, with the request's incident context | as S16 | 48 emergency requests (E1–E3) |
| S18 | Emergency vehicle during rush hour | partial | demand profile only | as S16, at the request's PM-rush time | as S16 | 10 emergency requests (E1–E3) |
| S19 | Multiple simultaneous incidents | full | INC035 + INC005 from a common start | yes | – | twin comparison, seed 42: F vs canonical -49.0 veh·h (-3.0 %), F vs B -9.5 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |
| S20 | Post-incident recovery | full | INC033 capacity 0.25 for 110 min + 180 min recovery | yes | – | twin comparison, seed 42: F vs canonical -30.3 veh·h (-2.4 %), F vs B -7.8 veh·h (`experiments/phase2b/hardening/results/scenario_coverage.csv`) |

Coverage: 15 full, 5 partial, 0 experimental-only. All 20 scenarios now have Phase 2B evaluation evidence. The 10 scenarios without strategy-matrix runs have one-seed paired twin comparisons (F vs canonical choice and F vs B, adoption 0.5).

Not applied anywhere: focus_zones of profiles P08/P09 (no S01-S20 scenario uses them).

Comparison execution: `lockstep_paired`. The two sides advance alternately, interval by interval, in one worker thread. This is deterministic, not parallel.
