# Dataset methodology (V1 and V2)

TransitIQ datasets are **hybrid**. The road geometry is real (OpenStreetMap). Road attributes are estimated. Demand, traffic
states, incidents and weather are **synthetic**. Calibration uses one small real dataset, DhaTraX. Nothing in
`datasets/synthetic/` is an observation of Dhaka traffic.

## 1. Pipeline

```
OSM (Overpass via OSMnx) ──► build_road_network.py ──► road_edges / road_nodes (attributes + provenance)
                                                    └► simulation subnetwork: 517 directed edges (trunk/primary/secondary + links)
OSM POIs ──► demand.py ──► 18 internal + 8 gateway zones, OD weights, hourly profiles
                               │
config/data_pipeline[_v2].yaml ┤
                               ▼
generate_traffic.py ──► queue_model.py (V1) or queue_model_v2.py (V2) ──► historical_traffic, od_demand, network_state,
        │                                                                 incidents, weather, demand_events, candidate_paths
        └► sensor layer: noise, missingness, labels
build_features.py ──► traffic_features, traffic_targets, split_manifest
validate_datasets.py (V1) / validate_v2.py (V2) ──► datasets/validation[/v2]
```

The single entry point is `python scripts/prepare_data.py --version v1|v2 --seed 42` (see `docs/reproducibility.md`).

## 2. Network

- OSM drive network for the study area: 6,267 nodes and 14,981 directed edges.
- Lanes, free-flow speeds and capacities are estimated from OSM tags where present and class defaults otherwise. Every value
  carries a provenance column.
- The simulation subnetwork is the strongly connected major-road core: 517 edges, 54 km.
- Audit: `docs/audits/road_network_audit.md`.

**V2 junction model** (`queue_model_v2.junction_attributes`):

- Edges under 25 m are **junction connectors**. Their end nodes are merged into junction clusters with union-find.
- An edge is an **approach** when it leaves one cluster and enters a junction cluster (at least 3 major legs, or at least 2 major
  approaches).
- Control type:
  - `signalized` if a node of the cluster carries the OSM `traffic_signals` tag (22 approaches)
  - `potentially_signalized` if at least 3 major approaches meet; inferred, 51 approaches
  - `unsignalized`, other approaches: 161
  - `midblock`: 103
  - `junction_connector`: 180
- Signals have a fixed 240 s cycle and 4 s lost time per phase. Each approach gets its own phase (DHUTS reports "counter
  clock-wise single phase operation"), with phases ordered by approach bearing, an equal green split and fixed random offsets.
- Capacity = saturation flow (1,500–1,900 veh/h/lane by class) × lanes × g/C for signals, × 0.75 for unsignalized approaches
  and × 0.85 midblock. The uncertainty band is ±25 %.

## 3. Demand

- Zone production and attraction come from OSM POI counts. Gateways are where major roads leave the window.
- Weekday and weekend hourly profiles are mixed AM / PM / off-peak OD patterns.
- Day-to-day variation, special events and Poisson realisation are seeded.
- Level: V1 uses 130,000 trips/day. **V2 uses 65,000 trips/day**, calibrated (`docs/calibration_report.md`).
- Routing: up to 4 candidate paths per OD pair (Yen k-shortest with an overlap filter). A logit split on the previous
  interval's experienced path times, with a habitual share.

## 4. Network loading

| aspect | V1 (`queue_model.py`) | V2 (`queue_model_v2.py`) |
|---|---|---|
| time | 5-min intervals, 30 s substeps | 5-min intervals, **10 s** substeps |
| running time | cohort advances at most one edge per substep | ring buffer with fractional running time; connectors crossed in the same substep |
| discharge | capacity per substep | capacity per substep; signal approaches only during their green window |
| storage | 2 × physical, floor 60 s of capacity | physical (length × lanes ÷ 7 m), floor = one substep of discharge |
| merging | proportional | proportional (origin entries compete with transfers) |
| blocked edges | vehicles deleted after 10 min ("gridlock release") | **no deletion**: stuck-vehicle forcing after 3 min (≤ 30 % of discharge) |
| reported travel time | density-scaled free-flow time + queue ÷ outflow | **Little's law**: (mean occupancy × interval + prior) ÷ (outflow + 1), decomposed into running, signal (Webster d1, capped) and queue delay |
| conservation | per edge and network-wide | per edge and network-wide; residual 0 |

Diagnosis and fixes: `docs/audits/gridlock_root_cause.md`.

## 5. Incidents and weather

- Incidents (accidents, breakdowns, closures) are drawn with assumed rates, severities and durations.
- Capacity multipliers apply on the affected edge, and closures block entry.
- Rain is a synthetic intensity series with HCM-type capacity and speed multipliers.
- V1 and V2 use the **same** incident, rain and event schedules (same seed).

## 6. Sensor layer and labels

- Observed speed = true speed × (1 + N(0, 0.03)), capped at 1.1 × free-flow speed. Counts get 5 % noise.
- Random missingness is 1.5 % of readings, plus sensor outages of 6-24 intervals (30 min-2 h) on 1 % of road-days. Closures give null speed.
- V2 adds `observation_age_intervals` (intervals since the last valid reading, carried across days), so no imputation is hidden.
- Labels:
  - V1: `congestion_level` with 4 levels, from the speed ratio thresholds 0.75 / 0.50 / 0.30
  - V2: keeps it, and adds `congestion_class`: free ≥ 0.75 > light ≥ 0.50 > moderate ≥ 0.30 > heavy ≥ 0.15 > severe
    (or standstill), plus `closed` and `unknown`
- V2 publishes the ground truth separately (`true_speed_kph`, `true_travel_time_sec`, delay components, `true_standstill`,
  `true_congestion_class`). These columns are excluded from features.

## 7. Features, targets and split

- Features use only information up to t: lags, causal rolling means, same-slot history from earlier days, upstream and
  downstream neighbour states, context and static attributes.
- Targets are observations at t + 1, 3 and 6 intervals. In V2 they also include the five-class label and the noise-free speed
  at t + 3 (evaluation only).
- Chronological split: 21 / 4 / 5 days, with 6-interval gaps; all roads of a timestamp fall in the same split.
- No resampling is done. Audit: `docs/audits/feature_leakage_audit.md`.

## 8. Calibration

- Staged: baseline, then one-at-a-time sensitivity, then a joint grid, then a shortlist, then seeds 42–44, then a 3-day
  uncontrolled check, then leave-one-site-out.
- The targets are DhaTraX space-mean speeds and flows at comparable signalized approaches, under a feasibility rule (≤ 1 %
  unfinished).
- Report: `docs/calibration_report.md`.
