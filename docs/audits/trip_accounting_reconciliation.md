# Trip accounting reconciliation (Issue 04)

**Question.** Phase 1.5 reported 1,816,967 generated trips, 1,815,938 completed and 152 unfinished for V2. These leave a difference of 877 trips. Where did they go?

**Answer.** Nothing was deleted. The 877 trips are two explicit engine counters that the Phase 1.5 summary did not list: **738 unserved trips** (demand generated for an origin-destination pair whose every candidate path was closed at that moment) and **138.56 trips removed by closure diversion** (vehicles already on an edge when it closed). With all categories, the accounting closes to −1.9 × 10⁻⁸ vehicles.

Source: `datasets/synthetic/v2/network_state.parquet`, last row (2026-09-30 23:55 +06:00). The counters are cumulative and are written every interval by `scripts/generation/queue_model_v2.py` (conservation statement in its module docstring, lines 41-42).

## Category definitions (mutually exclusive)

Every generated trip ends the run in exactly one of these states.

| Category | Engine counter | Definition |
|---|---|---|
| Completed | `cum_completed` | left the last edge of its path |
| In network (active) | `cum_in_network` | on an edge (running or queued) at the end of the run |
| Waiting at origin | `cum_waiting_at_origin` | generated, not yet admitted to the first edge |
| Unserved | `cum_unserved` | generated for an OD pair with **no open candidate path** at generation time (all paths contain a closed edge); never admitted |
| Diverted by closure | `cum_diverted_closure` | on an edge when it closed, or waiting for a path that closed and had no open alternative; removed from the network and counted here |
| Diverted by gridlock release | `cum_diverted_gridlock` | removed by the gridlock-release rule (V1 behaviour); the V2 engine forces stuck vehicles through instead, so this stays 0 |

Admitted trips (`cum_entered`) are the trips that reached a first edge: entered = completed + in network + diverted by closure (+ diverted by gridlock).

## V2 reconciliation (seed 42, 30 days)

| Quantity | Value (full precision) |
|---|---|
| Generated | 1,816,967.0 |
| Completed | 1,815,938.2070456736 |
| In network at the end | 152.22929551144523 |
| Waiting at origin at the end | 0.0 |
| Unserved | 738.0 |
| Diverted by closure | 138.5636588337404 |
| Diverted by gridlock release | 0.0 |
| **Sum of categories** | 1,816,967.0000000189 |
| **Residual** (generated − sum) | **−1.886 × 10⁻⁸** |
| Entered | 1,816,228.9999998566 |
| Generated − entered | 738.0000001 (= unserved) |

The fractional values are expected: the engine is a fluid model, so vehicles split over paths and substeps as real numbers. The residual is floating-point rounding over 259,200 substeps.

The 877 trips of Phase 1.5 are 738 + 138.56 = 876.56. The summary rounded the completed (1,815,938.2) and in-network (152.2) values down, which accounts for the remaining 0.44.

### Where the unserved trips occur

Unserved demand only arises while closures cut every candidate path of an OD pair:

| Day | Unserved trips |
|---|---|
| 2026-09-07 | 78 |
| 2026-09-14 | 479 |
| 2026-09-25 | 181 |
| other 27 days | 0 |

They come from 43 intervals with a closure on an edge that all candidate paths of some zone pairs share. This matches the network audit: 119 of 650 OD pairs have a single candidate path, and 65 edges disconnect zone pairs when closed ([road_network_audit.md](road_network_audit.md)). In a deployed system these trips would wait or take a path outside the candidate set. The model has no such path, so it reports them rather than inventing one.

## Categories that do not exist in this engine

| Brief category | Status |
|---|---|
| Cancelled requests | not modelled; covered by "unserved" when no path exists |
| Rejected demand | the same as unserved |
| Boundary exits | gateway zones are path destinations, so a trip that exits the area is "completed" at the gateway |
| Deferred trips | "waiting at origin": demand waits when the first edge has no storage; it is 0 at midnight on 30 September |
| Invalid OD pairs | none: every zone pair has at least one candidate path in `candidate_paths.parquet` (1,680 paths, 650 pairs) |
| Rounding | the fluid split; residual above |
| Reporting logic | the Phase 1.5 summary omitted two counters; corrected here |

## V2.1 reconciliation

Same demand realisation as V2 (seed 42; the V2.1 configuration changes only the signal cycles at night), so generated and unserved trips are identical. Source: `datasets/synthetic/v2_1/network_state.parquet`, last row.

| Quantity | V2 | V2.1 |
|---|---|---|
| Generated | 1,816,967.0 | 1,816,967.0 |
| Completed | 1,815,938.2070456736 | 1,815,977.0578816787 |
| In network at the end | 152.22929551144523 | 113.20310343912601 |
| Waiting at origin at the end | 0.0 | 0.0 |
| Unserved | 738.0 | 738.0 |
| Diverted by closure | 138.5636588337404 | 138.7390148703186 |
| Diverted by gridlock release | 0.0 | 0.0 |
| Residual (generated − sum) | −1.886 × 10⁻⁸ | +1.187 × 10⁻⁸ |

Unserved trips occur on the same days in V2.1 (78 on 7 September, 479 on 14 September, 181 on 25 September), because they depend only on the closure schedule and the candidate paths, which do not change. V2.1 ends the month with 39 fewer vehicles in the network, because shorter night cycles clear the late-evening queues sooner.

## How this is checked automatically

`validate_v2.py` checks the network-wide balance at every interval (maximum absolute residual) and the per-edge conservation residual. `tests/test_phase16_datasets.py` adds a regression test: the end-of-run categories must sum to the generated count within 10⁻⁶ for V2 and V2.1.
