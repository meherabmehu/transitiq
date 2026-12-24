# TransitIQ - Master Project Plan

**Predictive Urban Mobility Intelligence and Dynamic Traffic Optimization System**
*Predict Congestion. Optimize Mobility. Transform Cities.*

YSSE Innovation 1.0, Inter-Wing Hackathon 2026, Problem 05 (Smart Mobility). Study area: Dhaka, Bangladesh. Plan version: end of Phase 1.6 (final dataset engineering and Phase 2 readiness), 24 December 2026 (Asia/Dhaka). Submission deadline: 25 December 2026, 11:00 Asia/Dhaka.

> **Status in one line.** The data foundation is complete: Phase 1 (research, OSM network, V1 dataset), Phase 1.5 (audit, corrected engine, V2 dataset) and Phase 1.6 (supplementary real data, derived network data, V2.1 dataset, scenario data, ML readiness, Phase 2 handoff). The application (API, routing, coordinator, ML models, frontend, experiments) is **not implemented**. Every traffic value in this repository is **synthetic**. Road geometry, facilities, restrictions and signal tags are real OpenStreetMap data. The only real traffic measurements are DhaTraX (3 approaches, April 2026), used for calibration.

This plan was restructured in Phase 1.6 into 74 sections. The Phase 1.5 version (63 sections) is in Git history at commit `7b648b4`; its content is kept here, merged into the matching sections. Old section numbers are given as "(was §n)" where the content moved.

Supporting documents: [research](docs/research.md) · [final research review](docs/research/final_research_review.md) · [architecture](docs/architecture.md) · [algorithms](docs/algorithms.md) · [evaluation](docs/evaluation.md) · [API](docs/api_specification.md) · [frontend plan](docs/frontend_product_plan.md) · [traceability](docs/requirements_traceability.md) · [feature/dataset matrix](docs/feature_dataset_matrix.md) · [dataset inventory](docs/final_dataset_inventory.md) · [dataset sources](docs/dataset_sources.md) · [data dictionary](docs/data_dictionary.md) · [assumptions](docs/assumptions.md) · [limitations](docs/dataset_limitations.md) · [calibration](docs/final_calibration_report.md) · [V1/V2/V2.1 comparison](docs/dataset_v1_v2_v2_1_comparison.md) · [scenario catalog](docs/scenario_catalog.md) · [Phase 2 readiness](docs/phase_2_readiness.md) · [Phase 2 handoff](docs/phase_2_handoff.md) · [compliance](docs/competition_compliance.md) · [roadmap](docs/development_roadmap.md)

---

## Part I. Project and research

## 1. Final project identity

TransitIQ predicts short-term congestion on Dhaka's arterial network and recommends routes **for the network as a whole**, not just for one driver. Each recommendation accounts for the extra delay it imposes on other travellers (marginal cost) and for the recommendations already given (anticipated load). A hard fairness cap limits how much any individual is asked to give up. A digital-twin simulation compares this coordinated strategy with conventional routing under identical demand, incidents and seeds. Supporting features: network-wide impact analysis of diversions, emergency-vehicle routing with a simulated signal-priority corridor, and predictive congestion alerts.

**Primary research question:** *Can coordinated predictive route recommendations reduce total network travel time while limiting additional travel time for individual travellers?*

## 2. Competition background

(was §2) YSSE Innovation 1.0 Problem 05, Smart Mobility.

| Group | Requirements |
|---|---|
| Critical challenges C1-C8 | Traffic prediction, dynamic routing, network-level optimisation, demand analysis, road restrictions, multi-objective optimisation, data quality, scalability |
| Expected application | Road network representation, traffic information management, congestion prediction, dynamic route optimisation, alternative route comparison, geospatial visualisation, transportation analytics, performance evaluation under multiple scenarios |
| Judging focus F1-F10 | Problem understanding, research, architecture, working implementation, intelligent component, data validation, testing, evaluation, security/reliability, future scalability |
| Research questions Q1-Q5 | §4 |
| Constraints | 36-hour hackathon; free and open tools; honest disclosure of data and AI assistance |

Mapping: [docs/requirements_traceability.md](docs/requirements_traceability.md) and the feature/dataset matrix F01-F24 in [docs/feature_dataset_matrix.md](docs/feature_dataset_matrix.md).

## 3. Problem understanding

(was §3-4) Dhaka is among the most congested large cities, and openly licensed measurements are rare. DhaTraX, the only open machine-readable source found, covers three signalized approaches on single days in April 2026. Its comparable space-mean speed (flow ÷ density) has a median of **5.95 km/h** over 07-19 h; the 11.4 km/h spot-speed median used in Phase 1 is not comparable with link speeds ([dhatrax_provenance.md](docs/research/dhatrax_provenance.md)). Traffic is mixed (cars and microbuses 28-36 %, motorcycles 27-34 %, CNG auto-rickshaws 15-27 % at the DhaTraX sites). The arterial network is sparse, and OSM attributes are incomplete (93.9 % of edges in the study area lack `maxspeed`, 86.6 % lack `lanes`). Navigation apps optimise each trip separately; when many drivers get the same "best" alternative, the congestion moves instead of disappearing.

```mermaid
flowchart LR
  A[Demand > arterial capacity at peaks] --> C[Recurrent congestion]
  B[Incidents, rain, events] --> D[Non-recurrent congestion]
  S[Signal delay at major junctions] --> C
  E[Uncoordinated selfish routing] --> F[Load shifts to the same alternatives]
  G[Reactive information: current, not predicted state] --> F
  H[Missing / delayed / unreliable data] --> G
  F --> I[Higher total system travel time]
  C --> I
  D --> I
```

TransitIQ cannot add capacity. It addresses the controllable causes: **E** (coordination), **G** (prediction) and **H** (data-quality handling), and it measures how much they matter under **A, B and S**. Signal control itself is out of scope, except for the simulated emergency priority corridor (§40).

## 4. Research questions

(was §5)

| ID | Question | How answered |
|---|---|---|
| Q1 | Can shortest-route recommendations make the network worse? | Strategies A/B against D-F on peak, accident and closure scenarios; UE-SO and Braess theory |
| Q2 | How does the system adapt to unusual patterns? | Incident, rain and event scenarios; incident features; reliability flags; fallback chain |
| Q3 | What if many users get the same alternative? | Anticipated-load coordination (§34) against predicted-fastest (C); adoption sweep |
| Q4 | How to balance multiple objectives? | Hard constraints plus a weighted score; Pareto plot of TSTT against P95 detour (§33) |
| Q5 | How do prediction errors affect route quality? | Error-injection sweep; break-even error level |
| Primary | Coordinated predictive routing against individual detour | Paired experiments, strategies A-F ([evaluation](docs/evaluation.md)) |

## 5. Research findings

(was §6) From 26 verified Phase 1 sources ([docs/research.md](docs/research.md)) and the 20-topic Phase 1.6 review ([final_research_review.md](docs/research/final_research_review.md)):

1. **UE and SO.** Selfish routing reaches user equilibrium; the system optimum comes from routing on marginal cost MC = T + v·T' (Wardrop 1952). The price of anarchy is bounded (4/3 for linear latencies, Roughgarden & Tardos 2002), so large gains need scrutiny.
2. **Fairness.** Pure SO can disadvantage some drivers. Constrained SO keeps routes close to user-acceptable ones (Jahn et al. 2005). This is the basis of the fairness cap.
3. **Dynamics.** Static BPR has no queues or spillback. Queue-based network loading (Daganzo 1994; Peeta & Ziliaskopoulos 2001) is needed for credible evaluation.
4. **Signals.** Webster (1958) gives the delay at fixed-time signals; Little's law (1961) links occupancy, flow and travel time. Fixed-time cycles are often shortened off-peak ([FHWA Signal Timing Manual](docs/research/final_research_review.md)), which motivated the V2.1 time-of-day plans.
5. **Forecasting.** Persistence and historical-average baselines are strong; error measures need care with scale (Hyndman & Koehler 2006).
6. **Dhaka data.** No open segment-level speed histories, signal plans or OD matrices exist for the area. Real geometry plus synthetic traffic is the only honest option.
7. **Phase 1.6 data findings.** The audits in [docs/audits/](docs/audits/) established that (a) the simulated flow gap to DhaTraX is caused by demand, not by lane counts (2-6 lanes, median 3, median capacity 1,680 veh/h); (b) fixed 240 s signal cycles made night as slow as the peak, which a time-of-day plan corrects; (c) 26 % of candidate-path edges are junction connectors, which must not be reported as roads; (d) only 12 of the 30 signal-controlled clusters are confirmed by an OSM signal tag; (e) a 10 s substep is accurate and 30 s is not; (f) the full 30-day V2 regeneration is byte-identical to the stored dataset.

## 6. Existing transportation approaches

(was §7)

| Approach | Limitation that TransitIQ addresses |
|---|---|
| Consumer navigation (individual fastest route) | No network objective; herding onto shared alternatives |
| Static traffic assignment (Frank-Wolfe UE/SO) | Planning tool; no time dynamics, queues or real-time requests |
| Microscopic simulation (SUMO) | Realistic but heavy to install and calibrate in 36 h; kept as an optional cross-check |
| Deep spatio-temporal forecasting (GNNs) | Data-hungry; cannot be validated on synthetic data in 36 h |
| Adaptive signal control / RL | Needs real signal data; only a simulated emergency corridor is in scope |
| Emergency pre-emption systems | Hardware-based; we only estimate the benefit in simulation |

## 7. Research gaps

* No open Dhaka dataset links network-wide speeds, flows and signal timing over time.
* Few studies evaluate coordinated routing with an explicit per-traveller fairness cap on a mixed-traffic network with queues.
* Network-wide effects of a diversion (secondary congestion, recovery) are rarely reported alongside the direct gain.
* Emergency priority is usually studied at one corridor, not together with the delay it causes to general traffic.

## 8. Proposed innovation

(was §8)

1. **Coordinated predictive routing**: marginal-cost incremental assignment using *predicted* background flow plus *anticipated* TransitIQ assignments, so successive requests see an alternative's rising cost ([algorithms §6](docs/algorithms.md)).
2. **Hard individual fairness cap**: ETA ≤ (1 + ε) × fastest feasible ETA, with per-session detour credit.
3. **Independent evaluation loader**: results are measured in the dynamic queue simulator, not in the optimiser's own cost model.
4. **Network impact lab**: diversion effects measured on dependent roads, with recovery time.
5. **Emergency comparison**: E1/E2/E3 with the cost to general traffic.
6. **Honest Dhaka grounding**: real OSM network and facilities, estimated attributes with provenance, calibration against DhaTraX, and every gap disclosed.

## 9. Final objectives

(was §9)

| # | Objective | Measure | Status |
|---|---|---|---|
| O1 | Reproducible Dhaka data foundation | Validation passes; one-command rebuild per version | **Achieved** (V1, V2, V2.1) |
| O2 | Short-term forecasts at 5/15/30 min | Test MAE against persistence and same-slot history | Baselines frozen; models planned |
| O3 | Coordinated routing that lowers TSTT | ΔTSTT against B/C (target 10-20 %, **not a result**) | Planned |
| O4 | Bounded individual detour | Realised detour P95 ≤ 15 % | Planned |
| O5 | Interactive, reliable demo | End-to-end flow without failure; offline mode | Planned |
| O6 | Measured evidence | Paired results over at least 3 seeds with uncertainty | Planned |
| O7 | Emergency and impact analysis | E1/E2/E3 and diversion metrics on matched inputs | Data ready; pilots only |

## 10. User roles

(was §15-16)

| User | Need | Pages |
|---|---|---|
| Traffic operations officer | See the network state, foresee congestion, respond to incidents | Command Center, Incident Management, Predictive Intelligence |
| Emergency dispatcher | Fast ambulance routes to an accessible hospital | Emergency Response |
| Transport planner / researcher | Compare strategies, inspect fairness and network impact | Digital Twin, Network Impact Lab, Analytics |
| Traveller (simulated) | A good route with an honest ETA and a bounded detour | Route Planner |
| Judge / evaluator | Verify claims quickly | Analytics, reports |

User journeys: (1) operator adds an accident on Bijoy Sarani, sees the 30-min forecast turn red upstream, and watches new requests spread over 3 alternatives; (2) traveller Shyamoli → Mohakhali at 08:30 sees 3 routes, the cooperative one +6 % for them; (3) researcher runs a closure scenario for strategies B and F on seeds 42-44 and exports the TSTT and detour tables; (4) dispatcher compares E1 and E3 for a request and sees the delay imposed on cross traffic.

## 11. Functional requirements

(was §12)

| ID | Requirement | Prio |
|---|---|---|
| FR1 | Load and display the road network with congestion colours | P0 |
| FR2 | Serve current edge states with freshness flags | P0 |
| FR3 | Forecast speed and congestion level at 5/15/30 min per edge | P0 |
| FR4 | Recommend up to 5 diverse routes with ETA, detour and explanation | P0 |
| FR5 | Coordinate recommendations network-wide with a fairness cap | P0 |
| FR6 | Create, modify and remove incidents and closures; routes avoid closed edges and prohibited turns | P0 |
| FR7 | Run, pause, step and reset the simulation deterministically | P0 |
| FR8 | Side-by-side baseline against TransitIQ simulation | P0 |
| FR9 | Analytics: TSTT, travel times, queues, throughput, detours; CSV export | P0 |
| FR10 | Handle missing and delayed data with a fallback chain | P0 |
| FR11 | Batch experiments over scenarios × strategies × seeds | P1 |
| FR12 | Route preference modes: fastest, balanced, cooperative | P1 |
| FR13 | Network impact of a diversion on dependent roads | P1 |
| FR14 | Emergency routing E1/E2 and simulated signal priority E3 | P1 |
| FR15 | Predictive congestion alerts with hysteresis | P1 |
| FR16 | What-if analysis | P2 |

## 12. Non-functional requirements

(was §13)

| ID | Requirement | Target |
|---|---|---|
| NFR1 | Route API latency | P95 < 500 ms under a documented workload |
| NFR2 | Simulation speed | 1 simulated hour < 30 s wall time (517 edges); measured V2.1: about 110 s per simulated day |
| NFR3 | Reproducibility | Same seed gives identical outputs (verified for V1, V2, V2.1) |
| NFR4 | Offline demo | Runs without internet from local files |
| NFR5 | Security | Admin token for mutating endpoints, input validation, rate limits |
| NFR6 | Privacy | No real personal data; anonymous simulated vehicle ids |
| NFR7 | Maintainability | Modular monolith, typed Python, pytest |
| NFR8 | Accessibility | Colour-blind-safe congestion palette with text labels |
| NFR9 | Data honesty | Every synthetic value labelled; observed and assumed values separated |

## 13. Feature priority

The 24 features F01-F24 with their datasets, readiness and priority are in [docs/feature_dataset_matrix.md](docs/feature_dataset_matrix.md). Hackathon priorities: P0 = network map, traffic replay, routing A/B, coordinated routing with fairness (F), side-by-side twin, incidents, analytics, baseline prediction; P1 = trained prediction model, alerts, network impact lab, emergency E1/E2, E3 corridor; P2 = what-if, SUMO cross-check, quantile uncertainty.

## Part II. Data

## 14. Dataset inventory

83 dataset files (1,031.5 MB): 74 committed (43.0 MB) and 9 local-only large tables (988.5 MB) rebuilt from the seed.

| Group | Folder | Content | Classification |
|---|---|---|---|
| Road network | `datasets/processed/` | 14,981 OSM edges, 6,267 nodes, 517-edge simulation subnetwork | Real (OSM) |
| V1 / V2 / V2.1 traffic | `datasets/synthetic/`, `v2/`, `v2_1/` | 30 days × 288 intervals × 517 edges each, features, targets, splits, OD demand, incidents | Synthetic |
| Supplementary | `datasets/supplementary/` | 250 hospitals, 95 emergency facilities, 79 signals, 524 restrictions, 4,392 h weather, 2,000 emergency requests | Real (OSM, Open-Meteo); requests synthetic |
| Derived network | `datasets/derived/` | adjacency, movements, dependencies, criticality, alternatives, OD connectivity, bottlenecks, congestion events | Derived |
| Scenarios | `datasets/scenarios/` | S01-S20 catalog, 150 incidents, 80 diversions, 70 impact pairs, 100 emergency pairs, profiles, pilots | Synthetic |
| Calibration | `datasets/calibration/` | DhaTraX aggregates, experiments, comparisons and 20 charts | Observed reference + simulated |

Full inventory with sizes, row counts, checksums, Git status and rebuild commands: [docs/final_dataset_inventory.md](docs/final_dataset_inventory.md) and `datasets/manifests/complete_dataset_manifest.json`. The registry `datasets/dataset_registry.json` names the recommended version.

## 15. Dataset provenance

| Source | Classification | Used for |
|---|---|---|
| OpenStreetMap via Overpass (OSMnx), road graph and POIs | Real geographic data | Network, attributes, demand weights |
| OpenStreetMap via Overpass, hospitals, police, fire stations, restrictions, signal tags | Real geographic data (volunteer-mapped, not verified on the ground) | Emergency destinations, restrictions, signal locations |
| DhaTraX (Zenodo 10.5281/zenodo.22157752) | Real traffic measurements (third party, camera-derived) | Calibration reference only |
| Open-Meteo archive, Dhaka hourly weather | Real reanalysis-based weather | Weather profiles for scenarios |
| Everything in `datasets/synthetic/` and `datasets/scenarios/` | Synthetic | Training, evaluation, scenarios |
| `datasets/derived/` | Derived from the above | Network analysis |

DhaTraX identity, file checksums (the local zip is byte-identical to the Zenodo record), observed against derived columns, and measurement checks: [docs/research/dhatrax_provenance.md](docs/research/dhatrax_provenance.md), [docs/audits/traffic_measurement_verification.md](docs/audits/traffic_measurement_verification.md).

## 16. Dataset licensing

(was §21) OSM data © OpenStreetMap contributors, ODbL 1.0 (attribution, share-alike for derived databases). DhaTraX: CC BY 4.0, attribution to A. Protim Roy and A. Enam (2026). Open-Meteo: CC BY 4.0, attribution "Weather data by Open-Meteo.com". Synthetic outputs are project outputs. No Google Maps data, no scraping of protected services, no personal location data. Details: [docs/dataset_sources.md](docs/dataset_sources.md).

## 17. Simulation assumptions

Path-based spatial-queue fluid model with an average vehicle; class-based capacities and free-flow speeds; signal locations from OSM tags plus topology inference; fixed-time signal timing (240 s, 4 phases by default) with V2.1 time-of-day cycles; logit plus habitual route choice on lagged travel times; zone demand from POI weights with assumed profiles; demand scaled to 0.5 of V1 (65,000 base trips per day). Full list with sources and sensitivity: [docs/assumptions.md](docs/assumptions.md).

## 18. V1 defects

(was §63.1-63.2) Found by the Phase 1.5 audit ([phase1_dataset_audit.md](docs/audits/phase1_dataset_audit.md), [gridlock_root_cause.md](docs/audits/gridlock_root_cause.md)):

* The V1 engine ignored the time vehicles were held between 30 s updates: the network space-mean speed was 8.6 km/h while the sensor layer reported 34 km/h.
* Results depended on the timestep (2.7 km/h at 60 s, 15.3 km/h at 5 s).
* The engine deleted 2,217 vehicles in 30 days, and 8 of 30 days had not recovered at midnight.
* No intersection delay; sub-25 m edges had storage and latency; the congestion label was almost constant (97.8 % free); the DhaTraX comparison used a spot speed.

V1 is kept byte-identical for comparison (`python scripts/prepare_data.py --version v1 --seed 42`).

## 19. V2 corrections

(was §63.3-63.6) The V2 engine (`scripts/generation/queue_model_v2.py`): 10 s substeps with a ring-buffer running time; zero-storage junction connectors; fixed-time signals on 22 OSM-signalized and 51 inferred approaches; Little's-law travel time split into running, signal and queue delay; stuck-vehicle forcing instead of deletion; separate `true_*` ground-truth columns. Calibrated against DhaTraX space-mean speed and flow: demand 0.5 × V1, cycle 240 s, score 3.15. V2 statistics: 1,816,967 trips generated, 0 deleted; comparable approach speed median 7.5 km/h (DhaTraX 5.95); approach flow median 264 veh/h (DhaTraX 1,776); network speed 07-19 h 17.4 km/h; recovery every day. Report: [docs/calibration_report.md](docs/calibration_report.md), comparison: [docs/dataset_v1_vs_v2.md](docs/dataset_v1_vs_v2.md).

## 20. V2.1 experiments

Phase 1.6 tested whether the V2 engine could be improved without changing the calibration target, the score or the 1 % feasibility rule ([docs/final_calibration_report.md](docs/final_calibration_report.md)):

| Experiment | Result |
|---|---|
| Signal timing screening (40 one-day runs) | A night cycle of 90 s raises the controlled-approach night speed ratio from 0.17 to 0.36 without changing the daytime score. Shorter midday cycles worsen the score; a saturation-proportional split is infeasible; a 1.25 saturation scale is unsupported by evidence |
| Multi-seed (5 seeds, 7 days) | Score V2 3.138 ± 0.022, V2.1 (N90) 3.138 ± 0.021. The score difference is within seed noise; the improvement is in temporal variation, not in the score |
| Demand 0.50-0.70 | Stable up to 0.55 (score 3.005). At 0.60 V2 is infeasible (1.39 % unfinished) and V2.1 marginal (0.63 %); from 0.70 the network gridlocks |
| Timestep 5 / 10 / 30 s | 10 s is within 2 % (speed) and 7 % (network speed) of 5 s; 30 s is off by 17-47 %. 10 s is kept |
| Travel-time validity | Little's-law edge travel time against FIFO cohort times: median absolute difference 1.7 % (P90 20.5 %); +13.7 % while queues grow, −5.8 % while they recover |

V2.1 = V2 engine + time-of-day signal plan N90 (90 s at night, 150 s transition, 240 s from 07:00 to 21:00), demand 0.5 × V1, equal split, saturation scale 1.0. Generated for 30 days (4,466,880 rows), 47/47 validation checks passed, network conservation residual 2.2 × 10⁻⁸.

## 21. Selected dataset version

**V2.1 is the recommended version** (`datasets/dataset_registry.json`: `recommended_application_dataset`, `recommended_ml_dataset` and `recommended_simulation_dataset` are all `v2.1`). It has the same daytime calibration as V2 and fixes the most visible V2 defect: on signal-controlled roads the peak/night speed ratio falls from 0.984 to 0.496, the share of those roads at least 10 % slower at the peak than at night rises from 22 % to 85 %, and the hour-of-day share of speed variance rises from 2.4 % to 18.6 % ([temporal_variation_audit.md](docs/audits/temporal_variation_audit.md)). V2 stays available for comparison and V1 is kept byte-identical. The choice is documented, not silent: the score does not prefer V2.1, the temporal-variation audit does.

## 22. Remaining limitations

The data are fit for building and demonstrating the Phase 2 system, with these limitations that the product and the presentation must state:

* **Synthetic observations.** Every traffic record in `datasets/synthetic/` is simulated. DhaTraX (3 sites, a few hours per day, April 2026) is a calibration reference only; there is no independent real-world holdout. ML accuracy on synthetic data does not establish real-world prediction accuracy.
* **Flow gap.** Simulated flow on the comparable approaches is about 15 % of the DhaTraX flow and of their capacity; the gap comes from demand, not from lane counts. Absolute flows are not presented as realistic.
* **Assumed signals.** Signal locations are partly inferred (18 of 30 controlled clusters have no OSM signal within 30 m) and all timings are assumed.
* **Weak daytime peak.** Peak/midday speed ratio stays at about 1.0; the V2.1 improvement is night versus day.
* **High demand gridlocks.** Above 0.6 × V1 demand the fixed-time network becomes infeasible; scenarios stay within the tested range.
* **ETA under changing queues.** Edge travel time is accurate in steady state but +14 % / −6 % while queues grow or recover.
* **Restrictions.** Only 1 of 25 OSM turn-restriction relations maps to the simulated network and 16 cannot be resolved; 6 candidate paths of the generator use a turn prohibited by the mapped restrictions (flagged; added alternatives are legal).
* **Signal-cycle aliasing.** 5-minute speeds contain a periodic red-time component from the fixed cycles, and signal phases repeat daily; synthetic short-horizon prediction accuracy is optimistic ([docs/ml/ml_dataset_readiness.md](docs/ml/ml_dataset_readiness.md) §4).
* **Connectors.** 180 junction connectors under 25 m are modelling devices, used by 99.5 % of candidate paths; they are excluded from road-level metrics.

Full list: [docs/dataset_limitations.md](docs/dataset_limitations.md), audit summary: [docs/audits/final_data_quality_audit.md](docs/audits/final_data_quality_audit.md).

## Part III. Network and simulation

## 23. Road graph representation

(was §26) Directed multigraph G = (V, E). Nodes are OSM junctions; edges are directed road segments with `road_id = "{u}_{v}_{key}"`, length, class, lanes, free-flow speed, capacity, storage, `oneway` and `routable`. Full network: 6,267 nodes and 14,981 edges. Simulation subnetwork: trunk/primary/secondary (+ links) inside the study area, 517 edges, 367 nodes, 54.0 km, strongly connected; 180 edges under 25 m are junction connectors. Derived network tables (Phase 1.6, `datasets/derived/`): road adjacency, structural and historical dependencies, criticality, up to 5 diverse alternatives per zone pair, route overlap, OD connectivity under closures, and bottlenecks. Loading and identifier details: [phase_2_handoff.md §6-9](docs/phase_2_handoff.md).

## 24. Geometry and coordinate systems

Storage and APIs use WGS84 (EPSG:4326). Metric work (lengths, snapping, buffers) uses UTM 46N (EPSG:32646). Edge geometry is the OSM polyline; `length_m` is the OSMnx geodesic length and `length_projected_m` the UTM length. Facilities are snapped to the nearest routable node within 500 m and reach the simulated network with an access leg of at most 2 km.

## 25. Road restrictions

Phase 1.6 mapped OSM restrictions to the network (`datasets/supplementary/turn_restrictions.parquet`): 499 edge-level rules (one-way and access; 419 on simulated edges) and 25 turn-restriction relations (1 on the simulated network, 8 on the full network only, 16 unresolved with the reason kept). `datasets/derived/intersection_movements.parquet` lists 772 movements at simulated junctions (417 through, 188 right, 66 left, 101 U-turn); 1 is prohibited by OSM. Restrictions are applied as a movement filter at the via node. Closed edges get capacity 0 and are excluded from routing.

## 26. Traffic signal representation

73 controlled approaches in 30 junction clusters: 22 approaches at OSM-tagged signals and 51 inferred from topology ([signal_approaches.parquet](datasets/derived/signal_approaches.parquet)). The Phase 1.6 OSM signal download found 79 signal nodes in the study area; 34 lie within 30 m of a simulated junction, covering 18 clusters, and 12 of the 30 controlled clusters have such a match. Timing is fixed-time: a cycle C, equal green split over the phases, phase offsets by approach; green at time t when (t − green_start) mod C < green. V2.1 changes C by hour (`signal_parameters.parquet`). **All timings are assumptions.**

## 27. Demand model

(was §25) 18 internal zones (k-means on network nodes, weighted by OSM POI counts with square-root dampening) and 8 gateways. Gravity-like OD weights, 35 % gateway share, 15 % background. Bimodal weekday profile, weekend factor 0.75, 6 demand events, rain multipliers. V2 and V2.1 use 0.5 × the V1 level (65,000 base trips per day); above about 0.55 × the signalized network becomes bistable and gridlocks on some days. Peak-hour profiles P01-P10 and special events EV01-EV07 for scenarios: `datasets/scenarios/peak_hour_profiles.json`, `special_events.json`.

## 28. Traffic simulation architecture

(was §27)

```mermaid
flowchart TD
  D[OD demand per interval<br/>Poisson, seeded] --> RC[Route choice<br/>logit + habit on lagged times]
  RC --> W[Origin waiting queues]
  W -->|storage available| L[Edge running buffer<br/>free-flow time]
  L --> Q[Edge queue]
  Q -->|green and capacity| J{Junction}
  J -->|connector, zero storage| L
  J --> X[Trip completed]
  INC[Incidents: capacity x multiplier<br/>closures: capacity 0] --> Q
  SIG[Signal plan<br/>V2.1: cycle by hour] --> J
  Q --> TT[Little's law travel time<br/>running + signal + queue delay]
  TT --> OBS[Observation layer<br/>noise, missing, outages]
  OBS --> H[(historical_traffic)]
```

Per 10 s substep: running vehicles advance; outflow ≤ capacity × green share × Δt; entry ≤ available downstream storage (spillback); stuck vehicles are forced through after a timeout rather than deleted. Conservation is checked per edge and network-wide. Trip accounting: [docs/audits/trip_accounting_reconciliation.md](docs/audits/trip_accounting_reconciliation.md).

## 29. Incident handling

(was §35) The generator applies 88 incidents in 30 days (minor and major accidents, breakdowns, road works, closures) as capacity multipliers; closures block inflow and divert waiting vehicles. The Phase 1.6 incident library (`datasets/scenarios/incident_library.parquet`, 150 templates) adds waterlogging, signal failure, public gatherings, heavy rain and road construction, each with the source of its parameters (config value or labelled assumption). In the app: an incident takes effect at the next substep, the router excludes closed edges immediately, predictions near the incident are flagged `reliability = low`, and recovery is monitored.

## 30. Peak-hour analysis

The demand profile has weekday peaks 08-10 h and 17-20 h. On V2 and V2.1 the signalized approaches carry most of the delay; the all-edge median speed ratio stays near 1 in every period because most edges are free-flowing. Temporal-variation findings by period, road type and control type: [docs/audits/temporal_variation_audit.md](docs/audits/temporal_variation_audit.md). Peak-hour profiles P01-P10 vary peak height, width and timing for scenarios.

## Part IV. Routing and optimisation

## 31. Alternative route generation

(was §28) Yen K-shortest paths on free-flow time with overlap ≤ 0.8 and detour ≤ 1.6 (Phase 1 prototype in `network_model.k_shortest_paths`; 1,680 candidate paths for 650 zone pairs). Phase 1.6 adds `datasets/derived/alternative_paths.parquet`: up to 5 alternatives per zone pair by the penalty method (detour ≤ 1.5, Jaccard overlap ≤ 0.8, penalty 1.6), and `route_overlap.parquet`. Zone pairs with a single path are flagged; they cannot benefit from rerouting.

## 32. Time-dependent routing

Dijkstra on time-dependent edge travel times: the cost of entering edge e at time τ is T_e(τ) from the prediction for the bin containing τ (5-min bins), plus turn penalties and signal delay where known. A* with a haversine / v_max heuristic is a P1 latency optimisation. FIFO holds approximately because bins are short and travel times change slowly.

## 33. Marginal cost routing

(was §29)

* BPR: T(v) = t0 [1 + α (v/c)^β], α = 0.15, β = 4 (provisional, not calibrated for Dhaka).
* Marginal cost: MC(v) = T(v) + v T'(v) = t0 [1 + α(1 + β)(v/c)^β].
* System objective: min TSTT = Σ_e Σ_τ v_eτ · T_e(v_eτ).
* Fairness: ETA(p*) ≤ (1 + ε) ETA(p_fast), ε ∈ {0, 0.10, 0.20} by mode, default 0.15 in experiments.
* Score: score(p) = w_n MCC~ + w_i ETA~ + w_r Risk~ + w_d Dist~ (min-max normalised within the candidate set), Risk = Σ_e max(0, v/c − 0.9) len_e.
* Overlap: overlap(p, q) = Σ_{e∈p∩q} len_e / Σ_{e∈p} len_e.
* Improvement (%) = (Baseline − Proposed) / Baseline × 100.

Derivations: [algorithms §4-9](docs/algorithms.md).

## 34. Network-level optimization

(was §30)

```text
for each request r (shuffled, 30-s batches):
    P = diverse_k_shortest(r, K=4) minus paths with closed edges or prohibited turns at predicted entry time
    for p in P: ETA[p] = Σ T_e(B + U), MCC[p] = Σ MC_e(B + U)     # B: predicted background, U: anticipated TransitIQ load
    F = {p : ETA[p] ≤ (1+ε) min ETA}                               # hard fairness cap
    p* = argmin_{p∈F} score(p);  U[e, bin] += 1 for e in p*
```

Because U is updated after each assignment, a shared alternative becomes more expensive with each request, which answers Q3. This is an incremental heuristic, not a proven global optimum ([algorithms §6](docs/algorithms.md)).

## 35. Traffic diversion

(was §36) Dynamic rerouting: every 5 simulated minutes, active trips are re-evaluated; a reroute happens only if the saving is ≥ max(2 min, 10 % of remaining ETA) and the last reroute was ≥ 5 min ago. Closures ahead and emergency vehicles always trigger a reroute. For experiments, diversion scenarios (`datasets/scenarios/diversion_scenarios.parquet`: 10 source roads × 8 diversion shares) move a share p of the trips using a road onto its alternative path for a time window.

## 36. Network-wide impact assessment

Question: when traffic is diverted from road r, which other roads change, by how much, and for how long? Inputs: `road_dependencies.parquet` (structural dependencies within 3 hops plus historical correlation of slot-adjusted deviations in the training period), `road_adjacency.parquet`, `network_impact_pairs.parquet` (matched source road, diversion share, window). Metrics: ΔTSTT including origin waiting, per-edge Δspeed and Δqueue by hop distance, secondary congestion, recovery time and residual vehicles. A Phase 1.6 **pilot** ran 3 roads × {0, 30, 100 %} for one day (`datasets/scenarios/pilots/`) to check that the pipeline produces these outputs; it is not an evaluation of any routing strategy. Method: [network_impact_methodology.md](docs/research/network_impact_methodology.md).

## 37. Fairness-aware routing

(was §31) Hard detour cap per request; per-session detour credit (a user who absorbed > 5 % gets ε = 0 next time within 24 h); a `fairness_fallback` flag when no alternative qualifies. Metrics: average additional travel time, P95 and maximum detour, predicted and realised fairness violations. Strategy F against E isolates the cost of fairness.

## 38. Emergency vehicle priority

Strategies E1 (normal routing), E2 (emergency-aware routing), E3 (simulated signal-priority corridor). Destinations: the 90 network-accessible hospitals of 250 in OSM (`hospitals.parquet`, `hospital_access_mapping.parquet`). Requests: 2,000 on test days 26-30 (`emergency_requests.parquet`) with reachability under closures. Vehicle profiles (`emergency_vehicle_profiles.json`) are simulation assumptions, not Dhaka operating rules. Method: [emergency_priority_methodology.md](docs/research/emergency_priority_methodology.md).

## 39. Emergency probe design

The aggregate fluid model has no individual vehicles, so an emergency vehicle is a **probe**: a tracked particle that takes the travel time of each edge it enters at its entry time. Passive probe (Phase 1.6 pilot, on stored V2.1 traffic): normal route = static free-flow route; aware route = route on travel times observed at request time; priority bound = the aware route with signal delay removed. The bound is an upper limit for E3, not an E3 result.

## 40. Simulated green corridor

E3 in an active simulation: when the probe is within a lead distance of a controlled approach on its route, that approach gets green (early green or extension) and the conflicting phases lose the same time; normal timing resumes after the probe passes, with a recovery period. Outputs: probe response time, delay imposed on cross traffic (ΔTSTT of other vehicles against the matched E2 run), recovery. No real signal is controlled.

## Part V. Prediction

## 41. Congestion prediction

(was §32) Targets: speed at +5, +15 and +30 min; congestion class at +15 min; event targets in `congestion_event_targets.parquet` (congestion within 5/15/30 min, heavy onset within 15 min, recovery within 15 min). Models in order: persistence, same-slot history (earlier days only), road average (training period), then linear, random forest and **XGBoost** (Phase 4). Fallback chain when inputs are missing or stale: model → same-slot history → neighbour mean → persistence, with a reliability flag. Frozen baselines: `datasets/validation/v2_1/baseline_metrics.json`.

## 42. Predictive alerts

Levels Normal / Watch / Warning / Critical / Closed / Unknown, from the speed ratio with thresholds 0.50 / 0.30 / 0.15. Hysteresis: a level is entered after 2 consecutive intervals and left after 2 intervals above the exit threshold (0.35 for the heavy levels), which reduces level switching. Events (`congestion_events.parquet`) record onset, peak, duration and recovery. Alert metrics: precision, recall, F1, false alerts per road-day, lead time. Method: [congestion_alert_methodology.md](docs/research/congestion_alert_methodology.md).

## 43. Prediction uncertainty

Each forecast carries an interval: residual quantiles of the validation period by horizon and road type (P1), or quantile regression (P2, optional). Reliability flag: low when inputs are missing, stale (> 10 min) or the road is inside an incident window. The UI shows the interval and the flag, never a bare point.

## 44. Machine learning feature sets

(was §33) `traffic_features.parquet` (V2.1): observed speed, speed ratio, flow, travel time; lags (5, 10, 15 min), rolling means (15, 60 min); same-slot history from earlier days only; upstream/downstream neighbour means; incident, closure and rain indicators; observation age and missing flag; calendar features; static road attributes. Two sets: **operational** (`datasets/manifests/operational_features.json`, available in a real deployment) and **simulator-enhanced** (`simulator_features.json`, adds true queue and utilisation, upper bound only). 12 leakage checks: `datasets/validation/v2_1/leakage_report.json`. Inventory: [docs/ml/feature_inventory.md](docs/ml/feature_inventory.md).

## 45. Model comparison

Phase 4 compares persistence, same-slot history, road average, linear regression, random forest and XGBoost per horizon, on the operational set, with the simulator set as an ablation. Reported overall and on the congested subset, by peak/off-peak, incident/normal and road type, with connectors excluded.

## 46. Chronological evaluation

(was §34) Split: train days 1-21, validation 22-25, test 26-30, with 6-interval (30 min) gaps so that no target crosses a boundary. All roads of a timestamp are in the same split. The road average and same-slot history use earlier data only. Test data are used once, at the end.

## Part VI. Application

## 47. Digital twin comparison

Two engine instances with the same seed, demand realisation, initial state, incident schedule, signal plan and weather run side by side, one per strategy. Frames stream to two synchronized maps. A run is valid only if the inputs match (checked by hashing the scenario inputs).

## 48. What-if scenario analysis

The scenario catalog S01-S20 ([scenario_catalog.md](docs/scenario_catalog.md), `datasets/scenarios/scenario_catalog.json`) defines matched inputs: normal days, peaks, accidents, closures, rain and waterlogging, demand surges, events, sensor failures, delayed information, prediction error, adoption levels, signal plans, diversions and emergencies. Each entry lists the datasets, strategies, parameters, seeds and metrics.

## 49. Analytics dashboard

Shows dataset information, traffic statistics, strategy comparisons, prediction metrics, fairness, emergency and scenario results with mean, standard deviation and 95 % CI across seeds; every number traceable to a stored result. Page 8 in [frontend_product_plan.md](docs/frontend_product_plan.md).

## 50. Backend architecture

(was §17, §38) Modular monolith: one FastAPI process with data, graph, state, simulation, prediction, routing, alerts, impact, emergency and analytics modules ([architecture §13](docs/architecture.md), [phase_2_handoff.md §27](docs/phase_2_handoff.md)).

```mermaid
flowchart LR
  REG[(dataset_registry.json)] --> LOAD[Data loader]
  LOAD --> GRAPH[Graph] & SIM[Simulation] & PRED[Prediction] & ALERT[Alerts] & IMP[Impact] & EMG[Emergency]
  SIM -- observations --> PRED --> ROUTE[Routing + coordinator<br/>A-F, E1-E3]
  GRAPH --> ROUTE
  PRED --> ALERT
  ROUTE & SIM & ALERT & IMP & EMG --> API[REST + WebSocket]
  SIM & IMP & EMG --> DB[(SQLite results)]
  API <--> UI[React + MapLibre]
```

## 51. Frontend architecture

(was §37) React, TypeScript, Vite, Tailwind CSS, shadcn/ui, MapLibre GL JS, Recharts, optional Deck.gl. Eight pages: Traffic Command Center, Intelligent Route Planner, Predictive Traffic Intelligence, Network Impact Lab, Digital Twin Simulator, Emergency Response, Incident Management, Analytics and Research. For each page the required datasets, future services, data fields, interactions, empty and failure states and demo purpose are in [docs/frontend_product_plan.md](docs/frontend_product_plan.md). Design principles: dense operations dashboard; colour-blind-safe palette with a text label for every level; no placeholder numbers; map first.

## 52. API contracts

(was §39) Endpoints: `GET /api/health`, `GET /api/network`, `GET /api/traffic`, `POST /api/routes`, `GET /api/predictions`, `GET /api/alerts`, `POST /api/simulation/{start,pause,reset,step}`, `POST /api/incidents`, `DELETE /api/incidents/{id}`, `POST /api/impact`, `POST /api/emergency`, `GET /api/analytics`, `POST /api/experiments`, `GET /api/experiments/{id}`. Schemas, units and errors: [api_specification.md](docs/api_specification.md); proposed response structures from the actual data: [phase_2_handoff.md §28](docs/phase_2_handoff.md).

## 53. WebSocket data flow

```mermaid
sequenceDiagram
  participant UI
  participant API
  participant SIM as Simulation
  UI->>API: WS /ws/traffic connect {scenario, seed, strategy}
  API-->>UI: snapshot (517 edge states, KPIs, sim time)
  loop every simulated 5 min
    SIM->>SIM: 30 substeps of 10 s
    SIM-->>API: edge states + KPIs + alerts
    API-->>UI: frame {seq, sim_time, edges[], kpis, alerts[]}
  end
  UI->>API: pause / step / reset
  Note over UI,API: on reconnect the client sends the last seq; the server resends a snapshot
```

A frame for 517 edges with 6 numeric fields is about 20 KB as JSON; heartbeat every 10 s.

## 54. Storage architecture

(was §40)

| Data | Store | Why |
|---|---|---|
| Road network | GraphML (raw), Parquet + GeoJSON (processed) | Reproducible, fast load, map-ready |
| Historical traffic, features | Parquet, one row group per day | Columnar, compressed, chunked reads |
| Supplementary, derived, scenarios | Parquet and JSON | Small, versioned in Git |
| Live state | In-memory NumPy arrays | 517 edges |
| Runs, incidents, experiments | SQLite | Zero setup, transactional |
| Models | Files in `ml/models/` with metadata JSON | Simple registry |
| Dataset versions | `datasets/dataset_registry.json` + manifests with SHA-256 | Single entry point |

Migration path: PostgreSQL + PostGIS, Redis, task workers ([architecture §12](docs/architecture.md)).

## 55. Error handling

(was §42)

| Failure | Detection | System response | Fallback | Verification test |
|---|---|---|---|---|
| Missing observation | NaN / quality flag | Estimate with a source flag | History → neighbours → persistence | Sensor-failure scenario, unit test |
| Stale data | observation age > 2 intervals | `stale=true`, UI warning | Last good state + prediction | Clock-skew test |
| Model file missing or corrupt | Load error | Health shows `model_loaded=false` | Same-slot history predictor | Delete-model test |
| No route (closures) | Empty candidate set | 200 with `NO_ROUTE` and reason | Nearest reachable node | Closure-all-paths test |
| Prohibited movement | Movement table | Path rejected | Next candidate | Restriction test |
| Hospital not accessible | `network_accessible = false` | Excluded with reason | Next accessible hospital | Emergency test |
| Disconnected origin/destination | Snap > 400 m | 422 `OUT_OF_COVERAGE` | - | Coordinate test |
| Invalid road id | Lookup miss | 404 `UNKNOWN_ROAD` | - | API test |
| WebSocket drop | Missed heartbeat | Client reconnects with backoff | Snapshot resync; REST polling | Kill-socket test |
| Simulation gridlock | Throughput < 10 % of capacity | Stuck-vehicle forcing (V2 engine) | Reset to seed | Surge scenario |
| Overload | Latency / 429 counters | Rate limit, batch queue | Precomputed alternatives | Load test |
| Data source down (OSM, Zenodo, Open-Meteo) | HTTP error | Cached raw files | `--offline` | Offline rebuild |
| Dataset missing or checksum mismatch | Manifest check at startup | Refuse to start with the file name | Rebuild command | Registry test |
| Demo machine failure | - | Offline mode | Recorded video + static results | Rehearsal |

## 56. Security and authorization

(was §41) Admin bearer token from the `TRANSITIQ_ADMIN_TOKEN` environment variable (never committed; `.env.example` only) for incidents, simulation control, signal-priority and experiments. Pydantic validation for every input: coordinates inside the study area, known `road_id`s, parameter limits (multiplier 0-1, duration 5-480 min, alternatives 1-5, diversion share 0-100 %). Rate limiting (120 requests/min per client by default); body size limits; CORS restricted to the frontend origin; read-only data directory at runtime.

## 57. Privacy

No real location histories; vehicle ids are simulation-generated and anonymous; `session_id` is optional and opaque; logs contain no coordinates linked to people. Hospital and police locations are public OSM features; emergency requests are synthetic.

## 58. Performance

Measured on the reference laptop (8 logical CPUs, 15.7 GB RAM): V2.1 generation about 110 s per simulated day; one-day controlled calibration run about 60-90 s. Targets: route API P95 < 500 ms; 1 simulated hour < 30 s; WebSocket frame every 1 s in the demo. Data load times and memory: [final_dataset_inventory.md](docs/final_dataset_inventory.md).

## 59. Scalability

(was §46) Precomputed candidate and alternative paths per zone pair; vectorised edge arrays; batch assignment in 30 s windows; prediction caching per step; async FastAPI with the simulation in a background task. Future: Redis state, sharded OD batches, PostGIS, streaming ingest, contraction hierarchies for city-scale routing.

## 60. Testing

(was §43) Implemented: 69 automated tests, all passing on 24 December 2026 (41 Phase 1/1.5 + 28 Phase 1.6: trip accounting, row layout, supplementary and derived data, alternatives between correct endpoints, scenarios, emergency requests, diversions, ML manifests, V2.1 signal plan); 47 validation checks per dataset version; leakage report; byte-level reproducibility checks (`compare_regeneration.py`). Results: `datasets/validation/v2_1/test_results.txt`. Planned: routing unit tests (closed edges and prohibited turns never used, fairness cap holds, overlap filter), API contract tests, simulation determinism after reset, ML leakage tests on training code, load test, frontend smoke tests, and the failure-mode tests of §55.

## 61. Reproducible experiments

(was §44) Paired design: for each (scenario, seed), all strategies use identical network, demand realisation, incidents, weather, signal plan and initial state; at least 3 seeds (42-44), 5 where runtime allows; warm-up excluded; unfinished trips counted with their elapsed time plus a penalty, and reported separately. Data commands:

```powershell
python scripts/prepare_phase_1_6.py --seed 42 --offline     # everything, from cached raw data
python scripts/prepare_data.py --version v2.1 --seed 42     # V2.1 traffic, features, manifest, validation
python scripts/prepare_supplementary_data.py --skip-download
python scripts/prepare_scenarios.py
python scripts/validate_datasets.py --version v2.1
```

Details: [docs/reproducibility.md](docs/reproducibility.md), [docs/evaluation.md](docs/evaluation.md). **No experiment results exist yet.**

## Part VII. Delivery

## 62. Team responsibilities

(was §50)

| Team size | Allocation |
|---|---|
| 3 | D1 backend + routing + coordinator; D2 simulation + ML + experiments; D3 frontend + integration + presentation |
| 4 | D1 backend + routing; D2 simulation + WebSocket + side-by-side; D3 frontend; D4 ML + alerts + experiments |
| 5 | As for 4, plus D5 on testing, failure modes, load test, docs and the presentation |

The frontend starts on mock JSON built from `datasets/samples/phase16/` and the handoff response structures.

## 63. Development roadmap

(was §49)

| Phase | Milestone | Status |
|---|---|---|
| 1 | Research, foundation, V1 dataset | **Done** |
| 1.5 | Audit, corrected engine, V2 dataset | **Done** |
| 1.6 | Final data engineering, V2.1, scenarios, ML readiness, handoff | **Done** |
| 2 | Road graph service, backend foundation, routing engine | Next (needs authorisation) |
| 3 | Steppable simulation and traffic state | Planned |
| 4 | Prediction models and alerts | Planned |
| 5 | Coordinated optimisation, fairness, impact, emergency | Planned |
| 6 | Frontend | Planned |
| 7 | Real-time integration and side-by-side simulation | Planned |
| 8 | Experiments and performance evaluation | Planned |
| 9 | Deployment, documentation, presentation | Planned |

Prioritised checklist (was §51), status after Phase 1.6:

| ID | Feature | Prio | Depends on | Acceptance criteria | Status |
|---|---|---|---|---|---|
| D1 | OSM network collection and processing | P0 | - | Connected, ≥ 200 sim edges, landmarks covered | ✅ Done |
| D2 | Synthetic traffic generator (V1, V2, V2.1) | P0 | D1 | Conservation, closures, determinism | ✅ Done |
| D3 | Features and split | P0 | D2 | No leakage, chronological | ✅ Done |
| D4 | Scenario data S01-S20 | P0 | D2 | Catalog valid, references exist | ✅ Done (data only) |
| D5 | Supplementary and derived network data | P0 | D1 | Schemas and tests pass | ✅ Done |
| B1 | Backend skeleton + health/network/traffic | P0 | D1 | Contract matches the handoff | ⬜ Planned |
| R1 | Time-dependent routing + alternatives | P0 | B1 | Closed edges and prohibited turns never used | ⬜ Planned |
| S1 | Steppable engine + reset | P0 | D2 | Deterministic; 1 h < 30 s | ⬜ Planned |
| I1 | Incident API | P0 | S1 | Effect at the next substep | ⬜ Planned |
| M1 | Baselines + XGBoost 5/15/30 | P0 | D3 | Reported against frozen baselines | ⬜ Planned (baselines frozen) |
| M2 | Prediction service + fallback | P0 | M1, S1 | Fallback when the model is missing | ⬜ Planned |
| C1 | Coordinator with fairness cap | P0 | R1, M2 | Cap never exceeded | ⬜ Planned |
| A1 | Alerts with hysteresis | P1 | M2 | Event metrics reported | ⬜ Planned |
| N1 | Network impact runner | P1 | S1 | Outputs follow `result_schemas.json` | ⬜ Planned (pilot done) |
| E1 | Emergency E1/E2/E3 | P1 | S1, R1 | Matched inputs; cross-traffic delay reported | ⬜ Planned (probe pilot done) |
| F1-F8 | Frontend pages | P0/P1 | B1 | Per page spec | ⬜ Planned |
| W1 | WebSocket frames | P1 | S1 | Reconnect + resync | ⬜ Planned |
| X1 | Experiment runner A-F × scenarios × seeds | P0 | C1, S1 | One-command reproducible | ⬜ Planned |
| L1 | Load test | P1 | B1, C1 | P95 documented | ⬜ Planned |
| X2 | SUMO cross-check | P2 | D1 | Qualitative agreement | ⬜ Optional |

Time budget and feature freeze: [docs/development_roadmap.md](docs/development_roadmap.md).

## 64. Acceptance criteria

(was §52) The final submission is acceptable when: (1) the demo flow of §69 runs end to end offline; (2) routes never use closed edges or prohibited movements (tested); (3) the fairness cap holds for every TransitIQ assignment (tested); (4) experiments A-F on at least the normal, peak, accident and closure scenarios over 3 seeds are reproducible from one command, and results are reported whatever the outcome; (5) the forecasting model is compared with the frozen baselines on the test split; (6) all documents reflect the actual state; (7) no secrets, oversized files or AI attribution are in the repository.

## 65. Hackathon minimum viable product

(was §54) If fewer than 12 hours remain: network map + traffic replay + routes (fastest against cooperative with the fairness cap), the persistence/same-slot predictor, the Command Center and Route Planner pages, and one accident comparison B against F on 3 seeds. Drop WebSocket (polling instead), the experiment API (CLI instead), Pareto analysis, load test, network impact lab, E3 and alerts. Fallbacks: recorded video plus static results if the live demo fails; precomputed replay files if live stepping fails.

## 66. Optional features

What-if policies (P2), SUMO cross-check (P2), quantile prediction intervals (P2), Deck.gl dense layers (P2), mixed-traffic classes (future), turn-level signal phases (future), city-wide coverage (future).

## 67. Deployment plan

(was §47) Local run (`uvicorn` + a built static frontend served by FastAPI), one start script, optional `docker compose` with two services. Everything works offline from repository files plus the locally rebuilt Parquet files. No cloud deployment and no paid services.

## 68. Offline demonstration

All data is local: the network, supplementary and derived files are in Git; the three large V2.1 tables are rebuilt with `prepare_data.py --version v2.1 --seed 42 --offline` and verified against the manifest checksums. The map uses local GeoJSON without a tile key. A replay mode serves stored V2.1 traffic if the live engine is not ready.

## 69. Presentation strategy

(was §57-58)

| Min | Content |
|---|---|
| 0-1 | Problem: Dhaka congestion, selfish routing moves congestion (Q1) |
| 1-2 | Research basis: UE and SO, marginal cost, fairness |
| 2-3 | Data: real OSM network and facilities, DhaTraX calibration, synthetic traffic honestly labelled; V1 → V2 → V2.1 corrections |
| 3-4 | Architecture and the coordinator algorithm |
| 4-7 | Live demo: Command Center at 08:00 → forecast → Route Planner Shyamoli → Mohakhali → Digital Twin with an accident on Bijoy Sarani → Analytics |
| 7-9 | Measured results with uncertainty (only those that exist) |
| 9-10 | Limitations, scalability path |

## 70. Judge questions and answers

(was §59)

| Question | Answer |
|---|---|
| Is the traffic data real? | Road geometry, facilities and restrictions are real (OSM). Traffic is synthetic, from a calibrated queue model. The only real Dhaka traffic measurements are DhaTraX, used for calibration. Every file is labelled. |
| Why not Google Maps traffic? | Its terms do not allow scraping, and it is not an open dataset. |
| Why not SUMO? | The custom model is deterministic, fast and fully understood; SUMO is an optional cross-check. |
| Why three dataset versions? | V1 had a numerical artefact; V2 fixed the engine; V2.1 adds time-of-day signal plans. Each is reproducible and compared in [the comparison](docs/dataset_v1_v2_v2_1_comparison.md). |
| How do you avoid sending everyone to the same alternative? | Anticipated load: each assignment raises the marginal cost of its edges for the next request (§34). |
| Is it fair to the individual? | Hard cap ETA ≤ (1+ε) × fastest, per-session credit, and the realised detour distribution is reported. |
| Isn't the evaluation circular? | No: the optimiser uses its own cost model, but results are measured in the independent queue simulator. |
| How good is the prediction? | Reported against frozen persistence and same-slot baselines on a chronological test split with gaps. No result is claimed before it is measured. |
| Does the emergency corridor control real signals? | No. It is simulated, and its cost to other traffic is reported. |
| Does it scale? | 517 simulated edges now; precomputed alternatives, A*/CH, Redis and sharded batches for larger networks (§59). |
| What is the biggest weakness? | One small observed traffic source, a flow-level gap and estimated signal timing (§22). |
| What did AI tools do? | Assisted with search, drafting and code. The team verified sources and ran and validated all outputs ([compliance](docs/competition_compliance.md)). |

## 71. Competition compliance

Free and open tools only; licences of every library and dataset in [docs/competition_compliance.md](docs/competition_compliance.md); synthetic data disclosed in every file (`data_source` column) and document; AI assistance disclosed; no secrets, real `.env` files or personal data in the repository; large files rebuilt locally from a seed rather than committed.

## 72. Research references

(was §60) Main references (full verified lists in [docs/research.md](docs/research.md) and [final_research_review.md](docs/research/final_research_review.md)):

1. Wardrop, J. G. (1952). Some theoretical aspects of road traffic research. doi:10.1680/ipeds.1952.11259
2. Roughgarden, T., Tardos, É. (2002). How bad is selfish routing? J. ACM. doi:10.1145/506147.506153
3. Braess, D., Nagurney, A., Wakolbinger, T. (2005). On a paradox of traffic planning. Transp. Sci. doi:10.1287/trsc.1050.0127
4. Jahn, O., Möhring, R. H., Schulz, A. S., Stier-Moses, N. E. (2005). System-optimal routing of traffic flows with user constraints. Oper. Res. doi:10.1287/opre.1040.0197
5. Eikenbroek, B., Still, G., van Berkum, E. (2022). Improving the performance of a traffic system by fair rerouting of travelers. EJOR. doi:10.1016/j.ejor.2021.06.036
6. Daganzo, C. F. (1994). The cell transmission model. Transp. Res. B. doi:10.1016/0191-2615(94)90002-7
7. Peeta, S., Ziliaskopoulos, A. K. (2001). Foundations of dynamic traffic assignment. Netw. Spat. Econ. doi:10.1023/A:1012827724856
8. Webster, F. V. (1958). Road Research Technical Paper No. 39, HMSO (exact title not re-verified from a catalogue).
9. Little, J. D. C. (1961). A proof for the queuing formula L = λW. Oper. Res. doi:10.1287/opre.9.3.383
10. Chandra, S., Kumar, U. (2003). Effect of lane width on capacity under mixed traffic conditions in India. J. Transp. Eng. doi:10.1061/(ASCE)0733-947X(2003)129:2(155)
11. Hyndman, R. J., Koehler, A. B. (2006). Another look at measures of forecast accuracy. Int. J. Forecasting. doi:10.1016/j.ijforecast.2006.03.001
12. Yen, J. Y. (1971). Finding the K shortest loopless paths in a network. Manage. Sci. doi:10.1287/mnsc.17.11.712
13. Boeing, G. (2017). OSMnx. CEUS. doi:10.1016/j.compenvurbsys.2017.05.004
14. Vlahogianni, E. I., Karlaftis, M. G., Golias, J. C. (2014). Short-term traffic forecasting. Transp. Res. C. doi:10.1016/j.trc.2014.01.005
15. Chen, T., Guestrin, C. (2016). XGBoost. KDD. doi:10.1145/2939672.2939785
16. Protim Roy, A., Enam, A. (2026). DhaTraX. Zenodo. doi:10.5281/zenodo.22157752
17. Koonce, P. et al. (2008). Traffic Signal Timing Manual. FHWA-HOP-08-024 (archived; superseded by the 2nd edition).
18. Sheffi, Y. (1985). Urban Transportation Networks. Prentice-Hall.

## 73. Phase 2 handoff

Start from [docs/phase_2_handoff.md](docs/phase_2_handoff.md): recommended version, paths, registry usage, loading, identifiers, units, schemas, timestamp lookup, simulation state, restriction and signal representation, hospital mapping, incident and emergency configuration, scenario usage, operational features, limitations, memory and load performance, modules, response structures, implementation order and the acceptance tests of the first backend milestone. Go / no-go: [docs/phase_2_readiness.md](docs/phase_2_readiness.md). Phase 2 starts only after explicit authorisation, and Phase 1 to 1.6 data and validation thresholds must not be changed to suit later results.

## 74. Completed work and remaining work

| Area | Status |
|---|---|
| Phase 1: research, OSM network, V1 dataset | Complete |
| Phase 1.5: audit, corrected engine, V2 dataset, calibration | Complete |
| Phase 1.6: supplementary real data, derived network, V2.1, scenarios S01-S20, pilots, ML readiness, registry, reproducibility, handoff | Complete with documented limitations ([docs/phase_1_6_completion_report.md](docs/phase_1_6_completion_report.md)) |
| Phase 2A: backend foundation (FastAPI infrastructure, configuration, security, database, WebSocket, provisional contracts; 137 tests) | Complete; merged into `main` |
| Phase 2B: prediction, routing strategies A-F, E1-E3, optimisation, alerts, incidents, digital twin, analytics, experiments | Backend complete with documented limitations ([completion report](docs/phase_2b_completion_report.md), [hardening report](docs/phase_2b_hardening_completion_report.md)) |
| Frontend (8 pages) | **Not started**; on hold until authorised |

Recommendation: **GO FOR PHASE 2 WITH DOCUMENTED LIMITATIONS** ([docs/phase_2_readiness.md](docs/phase_2_readiness.md)). Remaining data risks: synthetic traffic, flow about 15 % of observed, no independent holdout, assumed signal timing, weak daytime peak, signal-cycle aliasing (§22).
