# Network-wide impact assessment methodology (Phase 1.6, brief §16)

**Question:** what happens to the rest of the road network when traffic is diverted from a selected road?

**Phase 1.6 deliverables:**
- scenario pairs: `datasets/scenarios/network_impact_pairs.parquet`
- diversion configurations: `datasets/scenarios/diversion_scenarios.parquet`
- empty result schemas: `datasets/scenarios/result_schemas.json`
- a small **measured offline pilot**: `datasets/scenarios/pilots/network_impact_pilot_*`

The pilot is a feasibility test of the method. It is not an evaluation of a production strategy.

## 1. Three levels of impact

| level | roads | measured quantities |
|---|---|---|
| direct | the source (incident) road; the alternative roads that the diverted trips use | Δ travel time, Δ speed, Δ queue per interval |
| indirect | roads within 3 directed hops upstream or downstream of the source road (`road_adjacency`, `road_dependencies`); shared bottlenecks (`bottlenecks`, training period); connected junction clusters | the same, plus spillback (queue on upstream edges), secondary congestion (roads becoming Warning or worse that were not before) |
| network-wide | all 517 edges plus origin queues | total system travel time (TSTT), total waiting time, throughput (completed trips), congested-road count, affected demand, recovery time, unfinished trips, total queue |

`impact_type` in the result table classifies each road as one of:
- `direct_source`
- `direct_alternative`
- `indirect` (hop distance ≤ 3)
- `network`

## 2. Scenario pair design

Each pair holds everything fixed except the intervention:

| element | reference | intervention |
|---|---|---|
| network, signal plan | V2.1 configuration | identical |
| demand | Poisson draws from the same seed (42) | identical: draws happen before the route split, so every interval's realised OD demand is the same |
| initial state | empty network at 00:00, 8 h warm-up | identical |
| incident schedule | capacity × 0.3 (major accident) or closure on the source road, 08:00–10:00 | identical |
| random elements | controlled mode: no random incidents, rain or demand events | identical |
| route choice | logit + habitual split (V2 engine) | the same, then a fixed share *p* of the trips on the affected OD's paths through the source road is moved to a connected alternative candidate path, 08:00–10:00 |
| windows | measurement 08:00–10:00; recovery 10:00–13:00; day totals | same |

Rules for a diversion configuration (`diversion_scenarios.parquet`):
- The source road must carry the rank-0 route of at least 3 OD pairs. Each of those OD pairs must have an alternative route that avoids the source road, is contiguous, is legal under the mapped turn restrictions, and stays within 1.5 × the free-flow time (`alternative_paths`).
- Trips are never moved between unrelated or disconnected roads. A diverted trip keeps its origin and destination and follows a complete alternative path.
- Diversion proportions are 0, 10, 20, 30, 40, 50, 75 and 100 %, giving 10 source roads × 8 = 80 configurations. The 0 % entry is the reference.

## 3. Calculations

For road *r* and interval *t*:

    delta_travel_time(r, t) = intervention_travel_time(r, t) - baseline_travel_time(r, t)
    delta_speed(r, t)       = intervention_speed(r, t)       - baseline_speed(r, t)
    delta_queue(r, t)       = intervention_queue(r, t)       - baseline_queue(r, t)

Network totals over a window *W*, with dt = 300 s:

    TSTT(W) = sum_{t in W} [ sum_r occupancy(r, t) * dt / 3600  +  waiting_at_origin(t) * dt / 3600 ]   (vehicle-hours)
    delta_total_system_travel_time = intervention_TSTT - baseline_TSTT

**Unfinished demand and waiting outside the network.**
- TSTT includes vehicle-hours spent waiting at origins (trips generated but not yet admitted). A strategy cannot look good by keeping vehicles out of the network.
- Trips still in the network or waiting at the end of the evaluation day are reported separately as `delta_unfinished_trips_end`, and their accumulated time is already part of TSTT.
- Unserved trips (no open path) and closure diversions are counted (Issue 04 accounting) and compared between the pair members.
- Results are invalid if the vehicle conservation residual of either run exceeds 1e-6.

**Recovery time.** Minutes after the incident ends (10:00) until the per-interval TSTT difference stays within 1 % of the reference for 3 consecutive intervals.

**Congested road count.** Road-intervals with a true speed ratio below 0.30 (Warning or worse) in the window, intervention minus reference.

## 4. Pilot (measured, offline)

- Script: `scripts/diagnostics/phase16_pilots.py --pilot network-impact`.
- Runs: 3 source roads × {0 %, 30 %, 100 %} = 9 one-day runs of the V2.1 engine.
- Only diversions to existing candidate paths are used. The engine's route set holds those paths, while penalty-method alternatives exist only in the derived tables.
- Results (per road and interval, 08:00–13:00) follow the section 16 schema and are labelled `result_type = measured_offline_pilot`.
- Summary values are in `network_impact_pilot_summary.json`. `docs/phase_1_6_completion_report.md` quotes them.

**Limits of the pilot:**
- one weekday
- one seed
- a fixed share, not an optimised strategy
- aggregate fluid model, so diverted shares are fractional flows, not individual vehicles

The pilot shows only that the pipeline measures direct, indirect and network-wide effects consistently. It does not show that any diversion strategy is beneficial.

## 5. Future production experiments (Phase 2+)

- Routing strategies A–F are compared on the same pairs at adoption levels of 0–100 %, with seeds 42–44 or more.
- Results go to the `network_impact_results` schema. No values are stored until those runs exist.
- Each comparison reports the mean and spread across seeds, and the worst affected road (fairness).
