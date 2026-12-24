# Emergency vehicle priority methodology (Phase 1.6, brief §17)

Scope: **simulation only**. TransitIQ has no authorisation to integrate with real signal control or emergency dispatch, and none is planned.
No patient data is created. No statement about hospital availability or capacity is made.

## 1. Three operating modes (future)

| mode | meaning | evaluable now? |
|---|---|---|
| 1. normal routing | emergency vehicle follows the free-flow shortest path, with no traffic information | yes: passive probe |
| 2. emergency-aware routing | route chosen on the travel times observed at request time (operational information only) | yes: passive probe |
| 3. simulated signal-priority corridor | hypothetical preemption / green wave on the route's controlled approaches | **no**: requires an active vehicle in the simulation. Phase 1.6 reports only an upper bound |

## 2. Why a probe, and what it can and cannot show

The V2 / V2.1 engine is an aggregate fluid model (vehicle quantities on edges, not individual vehicles). A single emergency vehicle can
therefore be evaluated in only two ways.

1. **Passive travel-time probe (Phase 1.6).**
   - The probe enters edge *e* at time *t* and leaves after the stored ground-truth travel time `true_travel_time_sec(e, interval(t))`, then moves on to the next edge.
   - The probe respects:
     - edge travel time, including queue and signal delay
     - road closures: a closed edge blocks the probe
     - route reachability
     - the vehicle class's access profile: fire service uses trunk to tertiary roads only
   - It does **not** affect other traffic, and other traffic does not yield to it.
2. **Active emergency vehicle simulation (future).** A tracked vehicle is injected into the engine, with its own queue position and with priority rules changing signal phases. This is needed to measure `additional_network_delay`, `additional_queue` and `recovery_time`.

The **hypothetical signal-priority bound** is the passive probe with the signal delay component (`signal_delay_sec`) removed on the route's controlled approaches. Travel time is floored at free-flow time.
- It is an optimistic upper bound for mode 3.
- It ignores the residual queue in front of the vehicle, transition constraints and the impact on conflicting approaches.
- **It is not an evaluated priority policy**, and documents must not present it as one.

## 3. Data

| file | content |
|---|---|
| `datasets/supplementary/emergency_requests.parquet` | 2,000 synthetic requests in the test period 26–30 Sept 2026: 75 % ambulance, 15 % fire, 10 % rescue. Periods: morning / evening peak, daytime, night. Scenarios: normal, existing accident, partial closure, complete closure, heavy rain, hospital access disruption, unreachable destination. Ambulance destination = the network-accessible OSM hospital with the fastest free-flow network time (a routing rule, not availability). `network_reachability` is computed under the scenario closures |
| `datasets/supplementary/emergency_vehicle_profiles.json` | simulation-only classes: ambulance, fire service, rescue vehicle |
| `datasets/scenarios/emergency_priority_pairs.parquet` | 100 matched comparisons: normal routing vs aware routing (passive probe feasible), and normal routing vs hypothetical signal priority (requires active simulation) |
| `datasets/scenarios/pilots/emergency_probe_pilot.parquet` | measured passive-probe ETAs for the aware-routing pairs; network-delay fields left empty |
| `datasets/scenarios/result_schemas.json#emergency_priority_results` | empty future schema |

## 4. Simulation-only priority policy specification (for Phase 3+)

| element | specification |
|---|---|
| eligibility | ambulance and fire service with `signal_priority_eligibility = true`; rescue vehicles routed only |
| request timing | priority requested when the vehicle is expected at the approach within one reporting interval (5 min) |
| priority duration | at most 60 s of green for the requesting approach (SP14); a green wave offsets consecutive approaches by the probe travel time (SP15) |
| conflicting requests | at most one active request per junction cluster; first come, first served; a later conflicting request waits |
| transition constraints | conflicting approaches keep a minimum green of 10 s before being cut; no phase skipped twice in a row |
| recovery | return to the base plan over 2 cycles |
| impact on ordinary traffic | measured as Δ TSTT and Δ queue of the affected junction clusters vs the matched reference (network-impact method) |
| failure conditions | destination unreachable (all approach edges closed) → `unserved_status = unreachable`; route blocked during the trip → `blocked_by_closure`; ETA beyond the dataset → `beyond_dataset_end` |

Preemption (normal operation transferred to a special control mode) and priority (phases shortened or extended) are kept
distinct, following the FHWA Traffic Signal Timing Manual, ch. 9 (`docs/research/final_research_review.md`, topic 8).

## 5. Evaluation fields

| field | Phase 1.6 status |
|---|---|
| `normal_eta`, `route_distance`, `unserved_status`, `affected_intersections` | measured for aware-routing pairs (passive probe) |
| `aware_route_eta`, `response_time_saved_aware_vs_normal` | measured (passive probe) |
| `hypothetical_signal_priority_bound_eta` | upper bound only |
| `priority_eta`, `additional_network_delay`, `additional_queue`, `recovery_time` | empty until an active simulation exists |

**Caveat on scenario incidents.** A request's scenario closures change the probe's routing. The stored traffic state, however, did not
simulate those scenario incidents. Their traffic effect, such as queues behind the closure, therefore needs the active simulation.
