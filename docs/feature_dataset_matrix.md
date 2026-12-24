# Feature-to-dataset dependency matrix (F01–F24)

**Phase 1.6 scope.** This phase prepares data foundations only. **No application feature is implemented.**

**Readiness** describes the *data* foundation:
- **Ready**: all inputs exist and are validated.
- **Ready with limitations**: inputs exist; documented gaps remain.
- **Partial**: some inputs exist.
- **Future**: depends on later-phase modules or data.

The recommended dataset is V2.1 (`datasets/dataset_registry.json`).
- Real: OSM, DhaTraX, Open-Meteo.
- Synthetic: V2.1 traffic and the scenario files.
- Derived: `datasets/derived/*`.

| ID | feature | real datasets | synthetic datasets | derived datasets | missing inputs | generation / validation | future modules | readiness | key limitation |
|---|---|---|---|---|---|---|---|---|---|
| F01 | Interactive Dhaka road network | OSM network (`datasets/processed/road_edges.*`, `road_nodes.*`), OSM hospitals and signals | — | `road_adjacency`, `intersection_movements` | entrance geometry for facilities | `build_road_network.py`; network audit; tests | map layer (MapLibre), network API | Ready | 517-edge simulation subnetwork, major roads only |
| F02 | Dynamic traffic simulation | network; DhaTraX (calibration) | V2.1 historical traffic (30 days) | `signal_parameters`, `road_attributes_v2` | observed signal timing; OD demand | V2 / V2.1 engine; `validate_v2.py --version v2.1`; determinism | simulation service, replay | Ready with limitations | assumed demand shape and signal plans; fluid model |
| F03 | Traffic congestion prediction | — | `traffic_features`, `traffic_targets` (V2.1) | `operational_features.json`, `bottlenecks` (train-period only) | real sensor feeds | `build_features.py`; `ml_readiness.py` (leakage + baselines) | prediction service (Phase 4) | Ready with limitations | synthetic truth; baselines only, no model |
| F04 | Intelligent route planning | network, restrictions | V2.1 travel times | `alternative_paths`, `od_connectivity` | live travel times | `build_derived_network.py`; contiguity / legality tests | routing service | Ready | restriction coverage: 9 of 25 OSM relations map to the network |
| F05 | Alternative route comparison | network | V2.1 | `alternative_paths` (1–5 per OD, ≤ 1.5 × detour), `route_overlap` | — | penalty method + existing candidates; overlap tests | routing UI | Ready | some OD pairs have a single feasible route (not padded) |
| F06 | Network-wide impact assessment | network | V2.1 engine; `diversion_scenarios` (80); `network_impact_pairs` | `road_dependencies`, `bottlenecks`, pilot results | production strategies | `phase16_pilots.py --pilot network-impact` (measured pilot) | impact lab service | Ready with limitations | pilot: 1 day, 1 seed, fixed shares |
| F07 | Coordinated traffic distribution | network | V2.1 engine; `adoption_profiles` | `alternative_paths`, `road_criticality` | coordination algorithm | adoption assignment is nested and anonymous | routing optimiser (Phase 3) | Partial | algorithm not built |
| F08 | Incident-based traffic simulation | network | `incident_library` (150), historical incidents | `bottlenecks.incident_recovery_min_mean` | observed incident statistics for Dhaka | geometry-compatibility checks | scenario runner | Ready with limitations | durations and severities are assumptions |
| F09 | Emergency vehicle priority | OSM hospitals (250; 90 network-accessible), fire stations | `emergency_requests` (2,000), `emergency_vehicle_profiles`, `emergency_priority_pairs` (100) | `hospital_access_mapping`, `od_connectivity` (zone/fire → hospital) | active vehicle simulation | passive probe pilot | emergency service | Ready with limitations | passive probe only; no hospital availability data |
| F10 | Peak-hour scenario analysis | — | `peak_hour_profiles` (10), V2.1 | congestion events | observed hourly demand | profile definitions | scenario runner | Ready with limitations | demand profile is an assumed shape |
| F11 | Predictive congestion alerts | — | V2.1 | `congestion_events`, `congestion_event_targets` (5/15/30 min) | predictions | hysteresis rules; future-only labels | alert service (Phase 4) | Ready | thresholds are definitions, not observed standards |
| F12 | Before-vs-after digital twin | network | matched pairs (`network_impact_pairs`, `emergency_priority_pairs`) | — | strategies to compare | identical seeds / demand / incidents verified in the pilot | twin simulator | Ready with limitations | same as F02 |
| F13 | Fairness-aware routing | network | V2.1 | `alternative_paths.detour_ratio`, `route_overlap` | fairness constraint implementation | detour bound 1.5 | routing optimiser | Partial | no equity data (income, mode) |
| F14 | What-if scenario analysis | network, weather | `scenario_catalog` S01–S20, all scenario templates | — | scenario runner API | catalog road IDs resolve (test) | scenario service | Ready | templates are hypothetical |
| F15 | Traffic demand heatmaps | OSM POIs (zone weights) | `od_demand`, `demand_zones` | `bottlenecks.demand_concentration_share` | observed OD | — | analytics | Ready with limitations | synthetic OD |
| F16 | Sensor failure handling | — | observation model in V2.1; `sensor_failure_profiles` (24) | `observation_age_intervals` | real sensor metadata | failure templates degrade observable columns only | prediction service | Ready | synthetic failure patterns |
| F17 | Explainable recommendations | network | V2.1 | `road_criticality`, `road_dependencies`, `alternative_paths` | explanation generator | — | routing UI | Partial | correlations are not causal |
| F18 | Prediction confidence | — | V2.1 targets | baseline errors by subset (`baseline_metrics.json`) | quantile models | — | prediction service | Future | no model yet |
| F19 | Simulated emergency signal priority | OSM signals (79; 34 matched to junctions) | `signal_plans` SP14 / SP15, `emergency_priority_pairs` | `signal_approaches` (observed vs inferred) | active priority simulation | specification only (`emergency_priority_methodology.md`) | simulation engine extension | Partial | upper bound only; 51 of 73 controlled approaches are inferred |
| F20 | Research analytics dashboard | all | all | comparison JSON + 20 charts | — | `compare_v1_v2_v21.py` | analytics page | Ready | — |
| F21 | Simulation replay | — | V2.1 5-min states; `signal_parameters` | — | replay API | determinism check (same seed reproduces) | replay service | Ready | 5-min aggregates, not vehicle tracks |
| F22 | Mixed vehicle simulation | DhaTraX class mix, RHD PCU (secondary) | — (engine is single-class) | DhaTraX PCU flow (comparison) | class-specific engine | — | engine extension (Phase 3+) | Future | aggregate mixed vehicles only |
| F23 | Environmental impact estimation (optional) | — | V2.1 veh-km by road and interval | — | emission factors for the Dhaka fleet | — | analytics (optional) | Future | no fleet or emission data collected |
| F24 | Public transport intelligence (research) | OSM bus stops (Phase 1 POIs) | — | — | GTFS / route data for Dhaka (none found openly) | — | future research | Future | no public transit data |

**Highest-value innovations.**
- F06 (network-wide impact) and F09 / F19 (emergency priority) have complete data foundations.
- Each also has a measured feasibility pilot: the diversion pairs and the passive probe.
- What remains is limited to the modules that Phase 2+ will build.
