# Routing Engine Report (Phase 2B)

Scope: the online routing engine of the backend (`backend/app/routing/graph.py`, `backend/app/services/routing.py`). All measurements below come from `backend/scripts/routing_audit.py` (output: [`backend/docs/results/routing_audit.json`](../backend/docs/results/routing_audit.json)) on the development laptop (8 cores, 16 GB, shared with other jobs) and from the backend test suite. Traffic is the **replayed synthetic V2.1 history**, not live Dhaka traffic.

## 1. Graph representation

* The routing graph is the simulated subnetwork: 517 directed edges and 367 nodes, loaded through the dataset registry. It is strongly connected.
* Search states are **edges**, not nodes. A transition `a → b` exists only if `datasets/derived/intersection_movements.parquet` lists the movement at the shared node with `is_valid_movement = true`. That gives 771 allowed movements and 1 OSM-prohibited movement.
* Parallel edges between the same node pair stay distinct, because the `road_id` includes the multigraph key.
* Routes are **edge-simple**: no road is used twice. A junction may be passed twice when that is the cheapest legal way, for example going around a block instead of a penalised U-turn.

  The first audit run used node-simple routes. It found 49 of 650 OD pairs unroutable on replay weights, because their cheapest legal path passed a junction twice. Those pairs were wrongly rejected; switching to edge-simple routes fixed it.

## 2. Hard constraints and legal coverage

| Constraint | How it is enforced |
|---|---|
| Road direction, one-way rules | Directed OSM graph (419 one-way edge rules are already mapped onto the simulated network) |
| OSM prohibited turns | Excluded from the movement table. 1 turn relation is mapped to the simulated network; 16 are unresolved and documented in `turn_restrictions.parquet` |
| Access restrictions (`access:no`, `access:permit`) | Not allowed as through roads. None of the mapped rules falls on the simulated network |
| Closures (dataset incidents and live incidents) | Edge removed from the search, not penalised |
| Endpoints and continuity | Every route is re-validated (`RoutingGraph.validate`) before it is returned. A failing route is dropped, never repaired silently |

U-turns have no OSM data for the simulated network. The policy: U-turns are allowed, but each one adds a 120 s penalty to the route's choice cost (not to its ETA), and each one is flagged in the response.

Legal coverage is therefore **limited to OSM-mapped restrictions**. It is not a complete record of Dhaka traffic rules.

Known illegal simulator routes: the audit re-checks the 1,680 generator candidate paths. It finds the same **6 paths with a prohibited turn** that Phase 1.6 found. A test confirms that the Yen alternatives on those 6 OD pairs never use the prohibited movement (`backend/tests/test_phase2b_core.py::test_known_illegal_generator_paths_are_detected_and_avoided`).

## 3. Strategies

The definitions are unchanged from [evaluation.md §2](evaluation.md):

| Id | Edge cost online | Prediction | Coordination |
|---|---|---|---|
| A | length | no | no |
| B | latest observed travel time; missing data falls back to same-slot history, then persistence, then free-flow (flagged) | no | no |
| C | predicted travel time (+15 min forecast) for the search; time-dependent ETA | yes | no |
| D | current time × marginal-cost factor at observed flow + anticipated load (ledger) | no | yes |
| E | as D on predicted times | yes | yes |
| F | as E, restricted to routes with ETA ≤ (1 + ε) · ETA_fastest (ε = 0.15 by default); `fairness_fallback` when only the fastest qualifies | yes | yes |

* **Candidate set.** Up to 3 + n alternatives come from Yen's algorithm on current times. A candidate is kept only if its cost is at most 1.6 × the best and its overlap with every kept route is at most 0.8.
* **Coordinated choice (D/E/F).** The route with the lowest marginal network cost wins; for F only fairness-feasible routes are eligible.
* **Ledger.** Each recommendation counts as anticipated load for 15 minutes: `vehicles × 4 veh/h` on each edge. A repeated request with the same key (session, OD, strategy) replaces its earlier entry instead of adding load.
* **Adoption is separate from recommendation.** The ledger records a route as `recommended`. It becomes `accepted` only when the client confirms it (`PATCH /routes/assignments/{id}`). Entries expire or are released.
* **Cost model.** The volume-delay function is the shared assignment core `app.intelligence.costs.EdgeCostModel` when it is installed; otherwise a BPR fallback (α = 0.15, β = 4). Its marginal-cost estimate is a planning approximation. The realised network effect is measured in the queue engine (see [network_optimization_report.md](network_optimization_report.md)).

## 4. Alternatives (measured, all 650 zone OD pairs)

| Weights | Routable | Routes with violations | Routes using a U-turn | OD pairs with 1 / 2 / 3 / 4 routes | Overlap with the first route, median (P90) | Cost ratio to the first route, median (P90) |
|---|---|---|---|---|---|---|
| Free flow | 650 / 650 | 0 | 0 | 192 / 285 / 138 / 35 (mean 2.03) | 0.65 (0.78) | 1.22 (1.46) |
| Replay state, 28 Sep 2026 08:00 | 650 / 650 | 0 | 0 | 158 / 257 / 145 / 90 (mean 2.26) | 0.63 (0.78) | 1.17 (1.43) |

OD pairs with only one route that meets the detour and overlap limits are reported as single-route (`reason` field). No artificial alternative is generated for them.

## 5. ETA and uncertainty

* **ETA is time-dependent.** An edge entered in the first 150 s uses the current time. Later edges use the +5, +15 or +30 min forecast, chosen by the elapsed travel time at entry (< 10 min, < 22.5 min, later). When no forecast is available, every edge uses the current time, and the response says so in `eta_sources`.
* **The ETA band combines two sources:** the prediction interval of the forecast, and the structural bias of the travel-time formula measured in Phase 1.6 (+14 % while queues grow, −6 % while they clear). It is computed as: low = ETA / 1.14 and high = ETA / 0.94, each widened by the forecast interval.
* **Reliability label.** `high`, `medium` or `low`, from the share of edges with a current observation and the width of the band.
* The ETA is **not** validated against independent real-world travel times, because no open Dhaka holdout exists.

**Measured reliability against the simulator** (`backend/scripts/eta_evaluation.py --predictor`, output `backend/docs/results/eta_evaluation.json`).
* **Sample:** 50 zone OD pairs (seed 42), one departure every 20 min from 06:00 to 21:40, 5 train days (7, 10, 14, 16, 20) and 5 test days (25–29); 24,000 trips, none blocked.
* **ETA:** the served ETA of the strategy C route with the served prediction model (`pred-v2.1-2026.12.24`).
* **Realised time:** a traversal of the same route on the simulator's true edge times. Error = ETA − realised.

| Test days (12,000 trips) | n | Bias | MAE | MAPE | Band coverage |
|---|---|---|---|---|---|
| All | 12,000 | −0.2 % | 37.6 s | 4.67 % | 92.3 % |
| Free flow at departure | 1,217 | +0.7 % | 3.5 s | 1.2 % | 100 % |
| Congested, growing (operational label) | 4,026 | −2.9 % | 42.4 s | 5.73 % | 84.6 % |
| Congested, clearing | 3,327 | +2.5 % | 50.7 s | 5.42 % | 95.3 % |
| Congested, stable | 3,430 | 0.0 % | 31.2 s | 3.93 % | 95.8 % |
| Simulator queue growing (evaluation label) | 4,253 | −2.3 % | 48.5 s | 6.31 % | 84.3 % |
| Trips longer than 22.5 min | 659 | −2.8 % | 143.0 s | 6.80 % | 88.0 % |

The same sign pattern as the Phase 1.6 measurement holds: the ETA is too short while queues grow and too long while they clear. The magnitude, however, is −2.9 % and +2.5 % for the served time-dependent ETA, much smaller than the +14 % and −6 % structural bias of the raw travel-time formula. The band misses mostly on the high side (7.2 % of trips are slower than the band, 0.4 % faster).

A per-condition correction factor (median realised / ETA on train days: 1.015 growing, 0.982 clearing) was tested. On test days it lowers MAE from 37.6 to 36.7 s and raises coverage from 92.3 % to 93.8 %, but the bias goes from −0.2 % to −0.3 %. It fails the pre-set rule (improve both MAE and bias), so it is **not served**. These figures describe the synthetic simulator only.

## 6. Dynamic rerouting

`POST /routes/reroute` re-plans from the current position. It switches only in these cases:

* The current route is blocked.
* The new route saves at least 10 % **and** at least 60 s.

Switches have a 300 s cooldown per session. Together these rules give hysteresis against oscillation. A test checks that the endpoint keeps an unchanged route and switches away from a closed road.

Whether rerouting improves realised outcomes is measured in the engine experiments; delayed information is covered by S13.

## 7. Latency (single process)

| Operation | P50 | P95 |
|---|---|---|
| Edge-based Dijkstra, one OD pair | 0.8 ms | 1.6 ms |
| Yen, 7 candidates | 45 ms | 106 ms |
| Full plan, strategy F (cold candidate cache, no forecast attached) | 55 ms | 121 ms |
| Full plan, cached candidates | about 3 ms | — |

* **Search speed-up.** Converting edge weights to Python lists once per search cut plan latency from about 300 ms to about 66 ms (cold cache).
* **Candidate cache.** Keyed by OD pair, replay interval, closure set and live-incident state, so a cache entry is never reused across different traffic states or incident conditions.
* **Concurrent API latency** is in the performance report ([phase2b_performance_report.md](phase2b_performance_report.md)).

## 8. Tests

`backend/tests/test_phase2b_core.py` covers:

* every OD pair routable and legal; the 6 illegal generator paths detected and avoided;
* closures excluded; weight changes reroute; Yen distinct, sorted and legal; parallel edges distinct;
* out-of-coverage and NaN coordinates rejected; discontinuity detected;
* each strategy A–F returns a legal route with a valid ETA band; the fairness cap holds;
* the ledger is idempotent and releasable; 40 concurrent requests keep it consistent;
* coordinated load spreading: strategy D uses ≥ 2 routes for 40 heavy requests on one OD pair, while strategy B uses 1;
* rerouting; operator-only optimisation.

## 9. Limitations

* Legal coverage is limited to OSM-mapped restrictions. U-turn legality is unknown.
* The marginal-cost factor is a volume-delay approximation of a queue model. Its predicted network effect is not a simulation result.
* The ledger is process-local and assumes a single worker.
* All traffic is synthetic. The flow gap (about 15 % of the DhaTraX reference flow) and the weak daytime peak of V2.1 carry over into every travel time.
