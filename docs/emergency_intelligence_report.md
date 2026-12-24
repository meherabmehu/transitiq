# Emergency intelligence report: E1 / E2 / E3 in the active engine (Phase 2B, Workstream E)

**Simulation only.** All numbers come from `experiments/phase2b/emergency.py` (command:
`.venv/Scripts/python.exe -X utf8 experiments/phase2b/emergency.py --s18 10`, runtime 755 s), raw rows in
`experiments/phase2b/results/emergency_results.csv`, per-interval network veh·h in `emergency_series.csv`. The engine is the
synthetic V2.1 fluid queue model; no real signal is controlled and no statement about real emergency operations, hospital
availability or Dhaka signal practice is made. Vehicle profiles are the simulation assumptions of
`datasets/supplementary/emergency_vehicle_profiles.json`.

## 1. Design

| element | implementation |
|---|---|
| requests | the 50 distinct requests of `emergency_priority_pairs.parquet` (100 pairs = 50 requests x {aware, priority}; S16: 2, S17: 48) **plus** the first 10 reachable S18 (PM rush) requests of `emergency_requests.parquet` = 60 requests (57 ambulance, 3 fire service). Disclosed subset of the 2,000 requests |
| traffic | one controlled weekday base trajectory (V2.1 demand draws, seed 42). Each request is mapped to its time of day on this day; its calendar day / weekday is **not** reproduced (limitation) |
| branch | from 30 min before the request time, 90 min long, with the request's context active for the whole branch: closed edges, capacity-reduced edges (x multiplier), heavy rain (config capacity/speed multipliers). Two branches per request: reference and priority, identical except for priority |
| probe | traverses its route edge by edge with the travel time the engine produced for that edge in the interval of entry; closed edges block; a single vehicle does not change the fluid traffic |
| E1 normal routing (strategy B cost) | among the 4 free-flow Yen candidate routes (legal movements, open, access profile) the one with the lowest current (lagged) travel time; fixed after departure |
| E2 emergency-aware | fastest path on current lagged travel times over the access-profile network (fire service: trunk-tertiary only), closed edges excluded, **re-planned every 5 min** |
| E3 simulated priority | E2 routing on the priority branch + priority windows: before every interval the probe's stop-line time at each controlled approach on its planned route (running time + queue discharge at saturation flow) is predicted; inside the next ~2 intervals the approach gets a 60 s green window [t - 20 s, t + 40 s], all other controlled approaches of the same junction cluster are held red for that window, at most one window per cluster at a time. The fixed-time plan then resumes unchanged; recovery is the dissipation of the queues built during the window. On a prioritised approach the probe needs running time + queue discharge if its actual stop-line time falls in its window (75 of 78 windows were hit), otherwise the engine time |
| implementation check | priority is injected through `green_s` / `green_start` properties of a `QueueModelV2` subclass; the engine reads them every 10 s substep. Verified: windows were active for a non-zero number of substeps in every request with a window, and the cross-street queues of the affected clusters changed (max +50.9 veh), i.e. the override reaches the dynamics |

## 2. Results (60 requests)

Denominators: 60 requests. Unreachable under the request's closures / access profile (no route exists; never invented):
**16 / 60** for E2 and E3, **18 / 60** for E1 (E1's 4-candidate set additionally found no open route for ER00043 and
ER00137). By context: complete closure 7 / 12 unreachable, hospital access disruption 9 / 12, the other contexts 0. All
reachable probes arrived within the branch (no `blocked_by_closure`, no `not_arrived_in_branch`).

Success (arrived / 60): E1 42 (70 %), E2 44 (73 %), E3 44 (73 %).

Trip time origin -> hospital for the **42 requests reached by all three** (s):

| | mean | median | P25 | P75 | max |
|---|---|---|---|---|---|
| E1 normal | 262.8 | 158.3 | 16.1 | 330.0 | 1,781 |
| E2 aware | 277.9 | 158.3 | 16.1 | 330.0 | 1,716 |
| E3 aware + priority | 139.1 | 83.9 | 16.1 | 180.2 | 688 |

* **E2 vs E1:** identical route and time in 36 of 42 requests (light traffic, the current-fastest candidate is also the
  aware route). E2 faster by > 1 s in 2 requests, **slower in 4** (ER00396 +487 s, ER01028 +281 s, ER00055 +64 s, ER00052
  +43 s). Mean E2 - E1 = **+15.1 s** (sum +635 s). Re-planning on lagged 5-min travel times can steer the vehicle into
  a queue that has formed since the last observation - a negative result kept on purpose. E2 reaches 2 requests that E1's
  candidate set cannot.
* **E3 vs E2:** faster in 23 of 42 requests, never slower; the other 19 have no controlled approach on the route. Median
  saving 55.5 s (30 % of the E2 time), mean 138.8 s; the total E3 time is 49.9 % lower than E2. 78 priority windows were
  requested (23 requests), 75 were met by the probe.
* Medians by context (s, E1 / E2 / E3): complete closure 454 / 454 / 210; existing accident 115 / 115 / 63; heavy rain
  83 / 83 / 42; hospital access disruption 536 / 480 / 301; normal 161 / 161 / 102.
* Fire service (3 S18 requests, access restricted): E2 1,341-1,716 s vs E1 1,059-1,781 s; E3 588-688 s.

**Effect on other traffic (E3 branch minus matched reference branch, from the request to the branch end, veh·h):** sum
over the 42 requests +65.3, median 0.0, positive (> 0.1) in 10 requests, negative (< -0.1) in 3. Most requests cost
nothing measurable because the windows are short; a few cost a lot when the held approaches are loaded: ER00095 (complete
closure, 08:25, 4 windows) +43.3 veh·h (+4.7 % of its reference 916 veh·h) with a cross-street queue up to +50.9 veh;
ER00396 (8 windows) +17.5; ER00052 (heavy rain) +10.4; ER00003 +3.7. Negative values arise because a window can also
release a long queue on the prioritised approach. **Recovery** (network veh·h back within 1 % of the reference for two
consecutive intervals after E3 arrival): immediate (0 min) in 37 of 40 requests with an arrival inside the window, 5-25 min
in 3, not recovered within the branch in 2 (ER00095, ER00396).

## 3. Interpretation and limits

* Signal priority is where the large gain is in this model (median -30 %, total -50 %), and it is not free: the cost
  falls on the cross streets and is concentrated in a few requests at loaded junctions. A dispatcher-side rule (skip
  priority at a junction whose conflicting approaches carry a long queue) would be the next thing to test.
* Emergency-aware re-routing (E2) gives almost nothing over the current-fastest candidate route (E1) in this light
  canonical traffic and is sometimes worse because it acts on 5-min-old information.
* The probe is passive with respect to the queue: it waits in the same fluid queue as other traffic (no lane yielding),
  except that on a prioritised approach the queue in front discharges at saturation flow. Real vehicles yield; this is a
  conservative assumption for E1/E2 and optimistic in that discharge is assumed perfect for E3.
* One base day, one seed (42), request weekday not reproduced, incident active from 30 min before the request; signal
  windows use the engine's 10 s substep; min-green / phase-skip constraints of the methodology are approximated by the
  single 60 s window per cluster.
* The Phase 1.6 passive pilot's "priority bound" is superseded for these 60 requests by the active E3 measurement.
