# Algorithm Design

Status: **design** unless marked *implemented (Phase 1)*. Implemented components are prototypes for data generation, not the production routing engine.

## 1. Graph representation

* Directed multigraph `G = (V, E)`; edge identity `road_id = "{u}_{v}_{key}"` preserves parallel roads and direction *(implemented)*.
* Edge attributes: length (m), lanes, free-flow speed, capacity c (veh/h), free-flow time t0 (s), storage, geometry, routable flag.
* Dynamic state per edge and interval τ: observed speed, flow, queue, incident multiplier, closure, predicted speeds for τ+1, τ+3 and τ+6.
* **Simple-graph algorithms** (networkx `shortest_simple_paths`, A*) run on a `DiGraph`. Parallel edges are collapsed to the one with minimum current cost, and the mapping `(u, v) -> road_id` is kept, so every returned path is translated back to true directed edge ids *(implemented in `network_model.py`)*.
* Restricted roads (`routable = False`) are excluded. Turn restrictions are **not** modelled (limitation; future work: an edge-based "line graph" with forbidden turn pairs).

## 2. Shortest-path routing (P0, Phase 2)

Four cost definitions on the same Dijkstra / A* core:

| Mode | Edge cost |
|---|---|
| Shortest distance | length_m |
| Free-flow fastest | t0 |
| Current fastest | latest observed travel time (fallback chain: observation -> same-slot history -> t0) |
| Predicted fastest | **Time-dependent**: cost of edge e entered at time t = predicted travel time for the interval containing t (FIFO-consistent label-setting Dijkstra over arrival time) |

A* heuristic: great-circle distance to the destination / maximum free-flow speed (admissible).

## 3. Alternative routes (P0)

*Implemented prototype:* scan up to 15 Yen candidates in increasing cost and accept a candidate only if

overlap(p, q) = Σ_{e ∈ p ∩ q} len(e) / Σ_{e ∈ p} len(e) ≤ 0.8 for all accepted q, and cost(p) ≤ 1.6 x cost(p*).

K = 3-5 for the API. **Route diversity** of a set P = 1 - mean pairwise overlap. Validation found 3 diverse alternatives for each of the 4 demo corridors.

## 4. BPR link performance

T(v) = t0 · [1 + α (v/c)^β], with α = 0.15, β = 4 (provisional).

* v: flow assigned to the edge during the interval (veh/h); c: effective capacity (veh/h) after incidents and rain; t0: free-flow time (s).
* Limitations: a static volume-delay function has no memory. It cannot represent queues carried between intervals, spillback into upstream links, or the capacity drop. It also lets v/c exceed 1 with finite delay. TransitIQ therefore uses BPR **only inside the optimiser** as a fast, differentiable congestion signal. **Evaluation** uses the independent dynamic queue loader (§10).

## 5. Marginal travel cost

MC(v) = T(v) + v · dT/dv = t0 · [1 + α (1 + β) (v/c)^β]

* T(v) is the cost the traveller experiences. v·T'(v) is the **externality**: the extra delay one more vehicle imposes on everyone else on that edge.
* Assigning each request to the path minimising Σ MC drives the flow toward the system optimum (Wardrop's second principle).
* Predicted demand: v on each edge per time bin = **background forecast** (from the ML model) + **anticipated TransitIQ assignments** already committed to that bin.

## 6. Coordinated predictive route recommendation (P0, Phase 5)

```text
input : batch R of OD requests (origin, destination, departure time, mode ∈ {fastest, balanced, cooperative})
state : U[e, τ] anticipated TransitIQ vehicles on edge e in time bin τ (decays as trips complete)
        B[e, τ] predicted background flow; c[e, τ] effective capacity; closed[e, τ]
for r in shuffle(R, seed) :                         # randomised order removes systematic ordering bias
    P   = diverse_k_shortest(r.o, r.d, K, cost = predicted travel time)
    P   = [p for p in P if no edge of p is closed at its predicted entry time]
    if P is empty: return NO_ROUTE(r) with reason
    for p in P:
        arrival times along p by propagating predicted travel times (time-dependent)
        ETA[p]  = Σ T_e(B + U at entry bin)
        MCC[p]  = Σ MC_e(B + U at entry bin)        # marginal network cost
    p_fast = argmin ETA
    F = {p : ETA[p] <= (1 + ε_r) · ETA[p_fast]}      # hard fairness constraint, ε from mode/credit
    choose p* = argmin_{p ∈ F} score(p)              # see §9
    commit: U[e, bin(e)] += 1 for e in p*
    record predicted detour  d_r = ETA[p*] / ETA[p_fast] - 1
re-evaluate active trips every 5 min with the stability rule (§8)
```

* **Avoiding one shared alternative (Q3)**: because U is updated after every assignment, the second, third, ... request sees the alternative's rising marginal cost. Load spreads instead of jumping wholesale to one detour.
* **Ordering bias**: randomised order per batch, plus batching in 30-second windows. An optional second pass reassigns the worst-off 10 % of requests (iterative refinement).
* This is an **incremental heuristic** of system-optimal assignment. It is not proven globally optimal.
* Complexity per request: O(K · Yen) + O(K · |p|). With K = 4 on a 517-edge network the target is < 50 ms per request.

## 7. Fairness-aware routing

* Hard constraint: ETA_selected ≤ (1 + ε) · ETA_fastest_feasible, with both ETAs computed with the **same** predictor at decision time. Default ε = 0.15; experiments use 0.05, 0.10, 0.15 and 0.20.
* Modes: **fastest** (ε = 0, pure individual), **balanced** (ε = 0.10), **cooperative** (ε = 0.20).
* If no alternative satisfies the constraint, recommend `p_fast` and flag `fairness_fallback = true`.
* **Equity across repeated trips**: per anonymous traveller-session detour credit. A user who absorbed a detour > 5 % gets ε = 0 on the next request (within 24 h).
* Report **predicted detour** (decision time) and **realised detour** (measured by the simulator against the counterfactual fastest route in the same simulation run) separately.

## 8. Route stability (anti-oscillation)

Reroute an active trip only if the new route saves ≥ max(2 min, 10 % of remaining ETA) **and** the last reroute was ≥ 5 min ago. **Exceptions**: a closure ahead on the route, or an emergency vehicle, always triggers rerouting. Hysteresis prevents flip-flopping between two near-equal routes.

## 9. Multi-objective scoring

Hard constraints: no closed or restricted edges; fairness cap; detour ≤ 1.6 x free-flow shortest.

Preferences (normalised within the candidate set, min-max to [0, 1]):

score(p) = w_n · MCC~(p) + w_i · ETA~(p) + w_r · Risk~(p) + w_d · Dist~(p)

* Risk = Σ_e max(0, predicted v/c - 0.9) · len_e (capacity risk); Dist = length.
* Defaults: cooperative (w_n, w_i, w_r, w_d) = (0.6, 0.2, 0.15, 0.05); balanced (0.35, 0.45, 0.15, 0.05); fastest = ETA only.
* The weights are policy choices. They are reported, and their effect is shown with a Pareto plot (total system time vs. P95 individual detour) instead of claiming a unique optimum.

## 10. Independent evaluation loader (avoids self-confirmation)

Strategies are evaluated by loading their route choices into the **dynamic queue model** (capacity-limited discharge, storage, spillback, queues carried over), *implemented (Phase 1) as `scripts/generation/queue_model.py`*. The optimiser never sees this model's internal state, only observations (optionally delayed or noisy, scenarios S08-S10). Metrics are computed from realised trajectories.

## 11. Data-generator algorithms (implemented, Phase 1)

| Component | Algorithm |
|---|---|
| Zones | k-means (scikit-learn) on UTM node coordinates; angular boundary sectors for gateways |
| Paths | Yen (networkx) + overlap filter |
| Route choice | Habitual share + multinomial logit on lagged path times |
| Loading | Path-based spatial queue with first-order running lag, density-dependent running speed, capacity discharge, storage-limited entry, multi-lane relaxation, closure diversion, gridlock release |
| Measurements | Edge travel time = running time + mean queue / outflow rate |
| Observations | Bernoulli + block outages, multiplicative noise |

## 12. Limitations

Heuristic (not exact) system optimum; BPR uncalibrated; no turn restrictions or signal timing; aggregate vehicles (no PCU by class); route choice of non-compliant drivers is a modelling assumption; all evaluation happens inside the simulation environment.
