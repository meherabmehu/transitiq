# Routing restrictions audit (V2.1 simulated subnetwork)

Source: `backend/scripts/routing_audit.py --sections restrictions legal_paths`; output in `backend/docs/results/routing_audit.json` (sections `restrictions` and `legal_candidate_paths`, audit run 2026-12-24T13:22:21+00:00 UTC). Inputs: `datasets/supplementary/turn_restrictions.parquet`, `datasets/raw/supplementary/osm_restrictions.json`, `datasets/derived/intersection_movements.parquet` and the processed OSM network. The restrictions are real OpenStreetMap data, which is volunteer-mapped and sparse for Dhaka. Traffic is synthetic.

## 1. OSM turn relations

There are 25 OSM turn relations in the study area. Each one is classified by whether and how it can affect the 517-edge subnetwork:

| Classification | Relations |
|---|---|
| outside_subnetwork | 21 |
| not_a_simple_turn | 2 |
| enforced_on_subnetwork | 1 |
| implied_by_one_way_direction | 1 |

By canonical mapping status (Phase 1.6 label):

| Mapping status | Relations |
|---|---|
| unresolved_way_outside_network | 12 |
| mapped_full_network_only | 8 |
| unresolved_no_matching_edge_end | 2 |
| unresolved_multiple_members | 2 |
| mapped_sim_network | 1 |

2 relations act on the subnetwork. One is enforced as a prohibited movement in the routing graph (1 prohibited movement). The other is implied by one-way direction. Of the 16 relations labelled `unresolved_*` in Phase 1.6, 13 lie outside the subnetwork and 2 are not simple turns (none of their members is in the processed network). The remaining one (18611520, `no_right_turn`) is already enforced by direction: its to-way is one-way towards the via node, so the movement does not exist in the directed graph. None of the 16 can therefore produce an illegal route on the simulated network.

| OSM relation | Type | Canonical mapping status | Classification | Reason |
|---|---|---|---|---|
| 6675244 | no_u_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; via-way relation |
| 6675247 | no_u_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; nearest subnetwork node 885 m away; via-way relation |
| 6675250 | no_u_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; nearest subnetwork node 885 m away; via-way relation |
| 6675252 | no_u_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; nearest subnetwork node 885 m away; via-way relation |
| 8062730 | no_left_turn | mapped_full_network_only | outside_subnetwork | from and to-way not part of any simulated subnetwork edge; nearest subnetwork node 0 m away |
| 8820635 | no_right_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; nearest subnetwork node 3382 m away |
| 9060223 | no_straight_on | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; nearest subnetwork node 3386 m away |
| 9925333 | only_right_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge |
| 10949552 | no_right_turn | unresolved_no_matching_edge_end | outside_subnetwork | from and to-way not part of any simulated subnetwork edge; nearest subnetwork node 1264 m away |
| 11364461 | only_straight_on | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; nearest subnetwork node 1277 m away |
| 12752619 | no_straight_on | unresolved_multiple_members | not_a_simple_turn | relation has 0 from-way(s) and 0 to-way(s); none of its members is in the processed network |
| 12752625 | no_right_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge |
| 12753148 | no_left_turn | unresolved_multiple_members | not_a_simple_turn | relation has 1 from-way(s) and 0 to-way(s); none of its members is in the processed network |
| 12753149 | no_left_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge |
| 14564404 | no_left_turn | mapped_sim_network | enforced_on_subnetwork | movement excluded from the routing graph |
| 16623120 | no_u_turn | mapped_full_network_only | outside_subnetwork | from and to-way not part of any simulated subnetwork edge; nearest subnetwork node 1151 m away; via-way relation |
| 16623121 | no_u_turn | mapped_full_network_only | outside_subnetwork | from and to-way not part of any simulated subnetwork edge; nearest subnetwork node 1331 m away; via-way relation |
| 16623122 | no_u_turn | mapped_full_network_only | outside_subnetwork | from and to-way not part of any simulated subnetwork edge; nearest subnetwork node 1030 m away; via-way relation |
| 16623123 | no_u_turn | mapped_full_network_only | outside_subnetwork | from and to-way not part of any simulated subnetwork edge; nearest subnetwork node 1030 m away; via-way relation |
| 17652839 | no_right_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge; nearest subnetwork node 1541 m away |
| 17652840 | no_right_turn | unresolved_way_outside_network | outside_subnetwork | from and to-way not part of any processed network edge |
| 17653097 | no_right_turn | mapped_full_network_only | outside_subnetwork | to-way not part of any simulated subnetwork edge; nearest subnetwork node 0 m away |
| 18611520 | no_right_turn | unresolved_no_matching_edge_end | implied_by_one_way_direction | the to-way edge 10027077018_1552436542_0 is one-way towards the via node, so the movement does not exist in the directed network; the restriction is already enforced by direction |
| 20171508 | no_right_turn | mapped_full_network_only | outside_subnetwork | from and to-way not part of any simulated subnetwork edge; nearest subnetwork node 1498 m away |
| 20995087 | no_left_turn | mapped_full_network_only | outside_subnetwork | to-way not part of any simulated subnetwork edge; nearest subnetwork node 0 m away |

## 2. Access rules

* OSM access rules in the study area: 80 (access:permit 54, access:no 26).
* Rules on simulated edges: 0; rules touching a simulated node: 0.
* Access-restricted edges in the routing graph: 0.
* `access` tags on simulated edges: <missing> 296, yes 221.

The routing graph still enforces access rules (`backend/app/routing/graph.py`). A road with `access:no` or `access:permit`, or with a non-through `access` tag (`no`, `permit`, `private`, `destination`, `delivery`, `customers`, `agricultural`, `forestry`), may be only the first or the last edge of a route. Rules are matched by road-id membership, not by the mapping label, so a regenerated table cannot silently drop a rule. For V2.1 this gives 0 edges.

One-way rules on simulated edges: 419. They are applied by the directed graph itself.

## 3. Generator candidate paths

Of the 1680 canonical generator candidate paths, 1674 are canonical legal, 6 are replaced by legal k shortest. The legal set is written to `datasets/operational/v2_1/candidate_paths_legal.parquet` (manifest with checksums, seed and generation command in the same folder). No path was removed.

| Path | OD | Violation | Canonical free-flow (s) | Replacement free-flow (s) | Replacement overlap with the illegal path |
|---|---|---|---|---|---|
| 809 | Z12->Z03 | prohibited turn 10013710126_10013710140_0 -> 10013710140_1574357018_0 | 562.43 | 563.02 | 0.972 |
| 819 | Z12->Z07 | prohibited turn 10013710126_10013710140_0 -> 10013710140_1574357018_0 | 526.44 | 530.0 | 0.993 |
| 854 | Z12->G02 | prohibited turn 10013710126_10013710140_0 -> 10013710140_1574357018_0 | 478.99 | 482.55 | 0.992 |
| 948 | Z14->Z07 | prohibited turn 10013710126_10013710140_0 -> 10013710140_1574357018_0 | 540.52 | 544.07 | 0.994 |
| 1643 | G07->Z07 | prohibited turn 10013710126_10013710140_0 -> 10013710140_1574357018_0 | 575.58 | 579.14 | 0.994 |
| 1652 | G07->Z11 | prohibited turn 10013710126_10013710140_0 -> 10013710140_1574357018_0 | 582.51 | 583.61 | 0.963 |

The canonical V2.1 dataset is unchanged. The 6 illegal paths remain in `datasets/synthetic/v2_1/candidate_paths.parquet`, and the generator's non-adopting traffic still uses them, which is a documented V2.1 limitation. The backend routing, the strategies and the experiments' adopters use only legal paths.
