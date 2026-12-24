# Road network and demand audit (GIS)

- Script: `scripts/diagnostics/network_audit.py`.
- Evidence: `datasets/validation/v1/{network_audit,demand_audit}.json` and the maps in `docs/audits/figures/`.
- The network is derived from OpenStreetMap (© OpenStreetMap contributors, ODbL). Attributes marked "estimated" are not
  measurements.

## 1. Full OSM network (study area)

| item | value |
|---|---|
| nodes / edges (directed) | 6,267 / 14,981 (routable: 6,263 / 14,955) |
| strongly connected components | 43; the largest holds 99.1 % of nodes |
| weakly connected components | 1 |
| class mix | residential 10,501, living_street 1,481, tertiary 952, unclassified 650, secondary 414, primary 399, trunk 293, motorway 10, links 279 |

## 2. Simulation subnetwork (trunk / primary / secondary and links)

| item | value |
|---|---|
| nodes / directed edges / length | 367 / 517 / 54.0 km |
| strongly connected | yes (1 component, no dead ends, no source-only nodes) |
| classes | primary 173, trunk 147, secondary 112, primary_link 35, trunk_link 31, secondary_link 19 |
| edge length | p05 8.9 m, p25 16.9 m, **median 57 m**, p75 135 m, p95 352 m |
| short edges | 148 < 20 m, **180 < 25 m**, 221 < 40 m |
| free-flow time | **337 edges < 10 s**, 479 < 30 s |
| undirected legs per node | 2: 195, 3: 145, 4: 26, 5: 1 |
| in-degree | 1: 225, 2: 135, 3: 7 |
| one-way edges | 81 % (dual carriageways are split into two one-way edges) |
| nodes tagged `traffic_signals` in OSM | 16 (21 in the full network) |

Implications for the V1 engine:

- 337 edges have free-flow times below the 30 s V1 substep. Those edges sit at OSM dual-carriageway junction geometry, where
  one physical junction becomes a cluster of 2–6 nodes joined by 5–20 m connectors.
- A queue model that treats each connector as a road with its own storage and one-substep minimum running time creates
  artificial bottlenecks and artificial queue space at every junction.
- V2 treats edges under 25 m as junction connectors (zero storage, passed in the same substep) and groups their nodes into
  junction clusters with union-find. See `docs/audits/gridlock_root_cause.md` and
  [network_short_edges.png](figures/network_short_edges.png).

## 3. Attribute provenance

| attribute | source |
|---|---|
| lanes | OSM `lanes` on one-way edges 379, OSM total ÷ 2 (rounded up) 24, class default 114 (22 % imputed) |
| free-flow speed | class default 514, OSM `maxspeed` 3 (effectively all estimated) |
| capacity (V1) | lanes × class per-lane capacity for all 517 edges (estimated) |
| quality flag | partial_osm 403, estimated 114 |

Map: [network_attribute_quality.png](figures/network_attribute_quality.png). Turn restrictions are not modelled; OSM
restriction relations are sparse in the area and were not processed.

## 4. Centrality and redundancy

- Edge betweenness, weighted by free-flow time, is concentrated: Gini 0.48. The top edges are Bijoy Sarani (0.26), the
  Tejgaon Link Road / Flyover chain (0.18–0.26) and Mirpur Road (0.19). See
  [network_betweenness.png](figures/network_betweenness.png).
- These are the same corridors where both engines first show persistent standstill (gridlock diagnostics).
- Closing one edge disconnects at least one zone pair for 65 of 517 edges. The worst cases are on Mirpur Road and New
  Airport Road, at 7.5 % of the 650 ordered zone pairs. See [network_closure_impact.png](figures/network_closure_impact.png).
- Closure scenarios on these edges remove routes; they do not just reroute. Some trips then have no feasible path inside the
  window and are counted as `diverted_closure`.
- Candidate paths per OD pair: 1 path for 119 pairs, 2 for 208, 3 for 147, 4 for 176. The median edge overlap between the
  best and second-best path is 68 %, so alternatives are often variations of the same corridor.
- 25 edges carry no candidate path. They hold no demand except through incidents and rerouting.

## 5. Demand structure (V1 synthetic demand)

| item | value |
|---|---|
| zones | 18 internal + 8 gateways (gateway = where a road leaves the simulation window) |
| trips | 3.63 M over 30 days; mean 121,122 per day (weekday mean 130,108, weekend mean 96,413) |
| largest zone production / attraction share | 8.5 % / 8.4 % (Z10) |
| internal–internal / gateway-involved / gateway–gateway | 65.0 % / 35.0 % / 22.2 % |
| intrazonal trips | 0 (removed by design) |
| shortest-path trip length (trip-weighted) | p25 2.5 km, median 3.6 km, p75 4.9 km, p95 5.8 km |
| shortest-path free-flow time | median 5.9 min, p95 10.0 min |

- Zone weights are OSM point-of-interest proxies, not an observed OD survey.
- Trips are short because the simulation window is about 4 km across.
- Gateway trips represent through traffic only up to the window edge, so trip-time metrics are window-internal.
- Map: [demand_zone_shares.png](figures/demand_zone_shares.png).

## 6. Findings

1. The topology is correct and strongly connected. No repair is needed.
2. Short junction-internal edges dominate the edge count (35 % under 25 m). This is the structural cause of the V1 numerical
   artefacts and is handled explicitly in V2.
3. Signal locations are known for only 16 nodes. V2 infers "potentially signalized" junctions where at least 3 major
   approaches meet. These are labelled `control_source = inferred_from_topology` and are not observed signals.
4. Speeds and capacities are almost entirely estimated. V2 keeps estimated capacity as an explicit, documented and
   sensitivity-tested assumption.
5. Corridor redundancy is low. Closures on Mirpur Road and New Airport Road disconnect zone pairs. This is a property of the
   window cut-out, not of Dhaka's full network.
