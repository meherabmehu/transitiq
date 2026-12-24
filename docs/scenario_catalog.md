# Scenario catalog S01-S20

Generated from `datasets/scenarios/scenario_catalog.json` (built by `scripts/generation/build_scenarios.py`, seed 42). The JSON is authoritative; this page is a readable copy. **No scenario has strategy results yet.** "Expected behaviour" is a hypothesis to check, not a measured outcome. Strategy letters follow [evaluation.md](evaluation.md): A shortest distance, B current fastest, C predicted fastest, D coordinated without prediction, E predictive coordinated, F predictive coordinated with fairness; E1/E2/E3 for emergency vehicles.

Common settings: V2.1 engine and configuration, 00:00 start from an empty network (warm-up to the scenario start), recovery window 180 min after the evaluation window, acceptance = vehicle conservation residual < 10⁻⁶ and the same seed reproduces the run. Known limitations for all: aggregate fluid model, assumed signal timing, synthetic demand.

## Summary

| Id | Name | Purpose | Start | Minutes | Demand profile | Reference | Intervention (future) | Status |
|---|---|---|---|---|---|---|---|---|
| S01 | Normal traffic | reference weekday behaviour | 08:00 | 120 | P03 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S02 | Morning rush hour | peak congestion and prediction | 08:00 | 180 | P02 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S03 | Evening rush hour | peak congestion and prediction | 17:00 | 180 | P05 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S04 | Weekend traffic | lower demand day type | 10:00 | 240 | P07 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S05 | Minor accident | local capacity loss | 10:00 | 18 | P02 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S06 | Major accident | spillback and diversion need | 10:22 | 98 | P02 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S07 | Complete road closure | rerouting and unserved demand | 09:04 | 158 | P02 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S08 | Heavy rain | network-wide capacity and speed loss | 09:41 | 209 | P05 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S09 | Waterlogging | severe local capacity loss (hypothetical location) | 10:25 | 435 | P05 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S10 | Demand surge | demand above calibrated level | 08:00 | 180 | P10 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S11 | Traffic diversion | network-wide impact of diversion | 08:00 | 120 | P02 | A (shortest distance) or B (current fastest travel time) | D-F (coordinated diversion) | pilot_executed |
| S12 | Sensor failure | prediction robustness to missing data | 08:00 | 120 | P02 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S13 | Delayed observations | stale inputs | 08:00 | 120 | P02 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S14 | Prediction error | routing robustness to forecast error | 08:00 | 120 | P02 | A (shortest distance) or B (current fastest travel time) | C / E (predicted fastest, predictive coordinated) under forecast error | future_phase |
| S15 | Partial recommendation adoption | compliance sensitivity | 08:00 | 120 | P02 | A (shortest distance) or B (current fastest travel time) | D-F at adoption 0/25/50/75/100 % | future_phase |
| S16 | Emergency vehicle | emergency routing in normal traffic | 08:00 | 120 | P03 | E1 (normal routing for the emergency vehicle) | E1 vs E2 | passive_probe_pilot |
| S17 | Emergency vehicle with accident | routing around incidents | 08:00 | 120 | P02 | E1 (normal routing for the emergency vehicle) | E1 vs E2 | passive_probe_pilot |
| S18 | Emergency vehicle during rush hour | peak emergency routing | 17:00 | 180 | P05 | E1 (normal routing for the emergency vehicle) | E1 vs E2 vs E3 (E3 requires active simulation) | passive_probe_pilot |
| S19 | Multiple simultaneous incidents | interacting disruptions | 08:22 | 101 | P05 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |
| S20 | Post-incident recovery | recovery dynamics | 12:39 | 110 | P02 | A (shortest distance) or B (current fastest travel time) | C-F (Phase 2+) | executable |

Status values: `executable` = inputs complete; runnable with the V2.1 engine (no routing strategy yet); `pilot_executed` = inputs complete; a Phase 1.6 data pilot was run; `passive_probe_pilot` = inputs complete; passive probe pilot on stored traffic; `future_phase` = needs a later-phase component (predictions or a routing strategy).

## Details

### S01 Normal traffic

* Description: Normal traffic (historical V2.1 days)
* Configuration: none (demand profile only)
* Affected roads: none / network-wide
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: free flow on most edges; delay concentrated at signal-controlled approaches (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`
* Status: executable

### S02 Morning rush hour

* Description: Morning rush hour (weekday 08-11)
* Configuration: none (demand profile only)
* Affected roads: none / network-wide
* Window: 08:00 for 180 min (evaluation 180 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: queues grow at controlled approaches and bottlenecks from 08:00, peak about 09:00-10:00 (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/peak_hour_profiles.json`
* Status: executable

### S03 Evening rush hour

* Description: Evening rush hour (weekday 16-20)
* Configuration: none (demand profile only)
* Affected roads: none / network-wide
* Window: 17:00 for 180 min (evaluation 180 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: evening queues similar to the morning; slower recovery after 20:00 (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/peak_hour_profiles.json`
* Status: executable

### S04 Weekend traffic

* Description: Weekend traffic (Friday / Saturday)
* Configuration: none (demand profile only)
* Affected roads: none / network-wide
* Window: 10:00 for 240 min (evaluation 240 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: lower demand (weekend factor 0.75); shorter queues (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/peak_hour_profiles.json`
* Status: executable

### S05 Minor accident

* Description: Minor accident
* Configuration: `{"incident_id": "INC001", "affected_edge_id": "2320081764_2984706161_0", "affected_intersection": 9822652892, "start_time": "10:00", "duration_minutes": 18, "capacity_multiplier": 0.55}`
* Affected roads: `2320081764_2984706161_0`
* Window: 10:00 for 18 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: local speed drop on the affected edge, short spillback, quick recovery (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, recovery time
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`
* Status: executable

### S06 Major accident

* Description: Major accident
* Configuration: `{"incident_id": "INC031", "affected_edge_id": "2418163975_2999716282_0", "affected_intersection": 2999716282, "start_time": "10:22", "duration_minutes": 98, "capacity_multiplier": 0.24}`
* Affected roads: `2418163975_2999716282_0`
* Window: 10:22 for 98 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: spillback to upstream edges; diversion benefit expected on alternatives (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, recovery time, secondary congestion
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`
* Status: executable

### S07 Complete road closure

* Description: Complete road closure
* Configuration: `{"incident_id": "INC051", "affected_edge_id": "9734226782_12836355204_0", "affected_intersection": 12836355206, "start_time": "09:04", "duration_minutes": 158, "capacity_multiplier": 0.0}`
* Affected roads: `9734226782_12836355204_0`
* Window: 09:04 for 158 min (evaluation 158 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: reroute; unserved trips for OD pairs whose every candidate path uses the closed edge (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, unserved trips, recovery time
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/derived/od_connectivity.parquet`, `datasets/derived/road_criticality.parquet`
* Status: executable

### S08 Heavy rain

* Description: Heavy rain
* Configuration: `{"incident_id": "INC096", "affected_edge_id": "ALL", "affected_intersection": null, "start_time": "09:41", "duration_minutes": 209, "capacity_multiplier": 0.86}`
* Affected roads: none / network-wide
* Window: 09:41 for 209 min (evaluation 209 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: network-wide capacity loss (about 14 %); speeds fall everywhere, most on near-saturated edges (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/weather_profiles.json`
* Status: executable

### S09 Waterlogging

* Description: Waterlogging
* Configuration: `{"incident_id": "INC106", "affected_edge_id": "6333909840_642586855_0", "affected_intersection": 642586855, "start_time": "10:25", "duration_minutes": 435, "capacity_multiplier": 0.5}`
* Affected roads: `6333909840_642586855_0`
* Window: 10:25 for 435 min (evaluation 435 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: severe local capacity loss for hours (hypothetical location); long spillback (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, recovery time
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/weather_profiles.json`
* Status: executable

### S10 Demand surge

* Description: Demand surge
* Configuration: none (demand profile only)
* Affected roads: none / network-wide
* Window: 08:00 for 180 min (evaluation 180 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: near-saturation: network speed falls sharply above 0.55 x V1 demand (calibration report) (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, unfinished trips, standstill edges
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/peak_hour_profiles.json`, `datasets/scenarios/special_events.json`
* Status: executable

### S11 Traffic diversion

* Description: Traffic diversion
* Configuration: `{"diversion_id": "DIV001", "source_road": "5612405821_6897347988_0"}`
* Affected roads: `5612405821_6897347988_0`
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: D-F (coordinated diversion)
* Expected behaviour: relief on the source road, extra delay on the alternative and its dependent roads (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, delta TSTT, secondary congestion, recovery time
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/diversion_scenarios.parquet`, `datasets/scenarios/network_impact_pairs.parquet`, `datasets/derived/road_dependencies.parquet`
* Status: pilot_executed

### S12 Sensor failure

* Description: Sensor failure
* Configuration: `{"sensor_profile": "SF03"}`
* Affected roads: none / network-wide
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: traffic unchanged; prediction inputs missing on the failed sensors (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, prediction MAE on affected roads
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/sensor_failure_profiles.json`
* Status: executable

### S13 Delayed observations

* Description: Delayed observations
* Configuration: `{"sensor_profile": "SF14"}`
* Affected roads: none / network-wide
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: traffic unchanged; prediction inputs stale (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, prediction MAE, route quality
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/sensor_failure_profiles.json`
* Status: executable

### S14 Prediction error

* Description: Prediction error
* Configuration: `{"forecast_error": "persistence baseline errors"}`
* Affected roads: none / network-wide
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C / E (predicted fastest, predictive coordinated) under forecast error
* Expected behaviour: route quality degrades as forecast error grows; break-even error level to be measured (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, TSTT, prediction MAE
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/validation/v2_1/baseline_metrics.json`
* Status: future_phase

### S15 Partial recommendation adoption

* Description: Partial recommendation adoption
* Configuration: `{"adoption_levels": [0, 25, 50, 75, 100]}`
* Affected roads: none / network-wide
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: D-F at adoption 0/25/50/75/100 %
* Expected behaviour: benefit of coordination changes non-linearly with adoption (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, TSTT, P95 detour
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/scenarios/adoption_profiles.json`
* Status: future_phase

### S16 Emergency vehicle

* Description: Emergency vehicle
* Configuration: `{"requests": 298}`
* Affected roads: none / network-wide
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: E1 (normal routing for the emergency vehicle); general traffic as in the reference day
* Future intervention: E1 vs E2
* Expected behaviour: emergency travel time close to the congestion-aware route time (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, response time
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/supplementary/emergency_requests.parquet`, `datasets/derived/hospital_access_mapping.parquet`
* Status: passive_probe_pilot

### S17 Emergency vehicle with accident

* Description: Emergency vehicle with accident
* Configuration: `{"requests": 1278}`
* Affected roads: none / network-wide
* Window: 08:00 for 120 min (evaluation 120 min, recovery 180 min)
* Reference strategy: E1 (normal routing for the emergency vehicle); general traffic as in the reference day
* Future intervention: E1 vs E2
* Expected behaviour: detour around the incident; some requests unreachable when the hospital access is closed (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, response time, unserved requests
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/supplementary/emergency_requests.parquet`, `datasets/scenarios/incident_library.parquet`
* Status: passive_probe_pilot

### S18 Emergency vehicle during rush hour

* Description: Emergency vehicle during rush hour
* Configuration: `{"requests": 424}`
* Affected roads: none / network-wide
* Window: 17:00 for 180 min (evaluation 180 min, recovery 180 min)
* Reference strategy: E1 (normal routing for the emergency vehicle); general traffic as in the reference day
* Future intervention: E1 vs E2 vs E3 (E3 requires active simulation)
* Expected behaviour: longest emergency delays at controlled approaches; signal priority bound largest here (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, response time, additional general traffic delay
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/supplementary/emergency_requests.parquet`, `datasets/derived/signal_approaches.parquet`
* Status: passive_probe_pilot

### S19 Multiple simultaneous incidents

* Description: Multiple simultaneous incidents
* Configuration: `{"incidents": ["INC035", "INC005"], "common_start_time": "08:22", "note": "both incidents start at common_start_time with their own duration and capacity multiplier"}`
* Affected roads: `11411630765_11411630760_0`, `4963776933_5612405821_0`
* Window: 08:22 for 101 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: two disruptions interact when their spillback areas overlap (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, recovery time, secondary congestion
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`, `datasets/derived/road_dependencies.parquet`
* Status: executable

### S20 Post-incident recovery

* Description: Post-incident recovery
* Configuration: `{"incident_id": "INC033", "affected_edge_id": "6235001291_4963776925_0", "affected_intersection": 4963776925, "start_time": "12:39", "duration_minutes": 110, "capacity_multiplier": 0.25}`
* Affected roads: `6235001291_4963776925_0`
* Window: 12:39 for 110 min (evaluation 120 min, recovery 180 min)
* Reference strategy: A (shortest distance) or B (current fastest travel time); current fixed-time signals
* Future intervention: C-F (Phase 2+)
* Expected behaviour: queues dissipate after clearance; recovery time measured until speed returns to the matched normal day (hypothesis, not a measured result)
* Metrics: network speed, TSTT incl. origin waiting, queue, unfinished trips, recovery time, residual queue
* Datasets: `datasets/synthetic/v2_1`, `datasets/scenarios/incident_library.parquet`, `datasets/derived/alternative_paths.parquet`
* Status: executable

## Supporting scenario files

| File | Content |
|---|---|
| `incident_library.parquet` | 150 incident templates (9 types) with parameter sources |
| `diversion_scenarios.parquet` | 10 source roads × 8 diversion shares |
| `network_impact_pairs.parquet` | matched source-road / share / window inputs; pilot rows marked |
| `emergency_priority_pairs.parquet` | 100 matched E1 / E2 / E3 inputs |
| `peak_hour_profiles.json` | P01-P10 demand profiles |
| `adoption_profiles.json` | nested adoption assignment for 0-100 % |
| `signal_plans.json` | SP01-SP15 signal-plan variants (assumptions) |
| `sensor_failure_profiles.json` | 23 sensor failure and delay profiles |
| `weather_profiles.json` | 5 rain profiles from Open-Meteo hourly data and the config |
| `special_events.json` | EV01-EV07 event demand profiles |
| `result_schemas.json` | column lists of future result tables (no values) |
| `pilots/` | network-impact and emergency-probe pilot outputs |

## Phase 1.6 pilot results (data checks, not strategy evaluations)

**Network impact pilot** (v2.1). Design: 1 weekday (2026-09-01), controlled mode (no random incidents, rain or events), seed 42, incident x0.3 capacity 08:00-10:00 on the source road, diversion applied 08:00-10:00, measurement 08:00-10:00, recovery 10:00-13:00. ΔTSTT = intervention − baseline (negative = less total travel time).

| Pair | Source road | Diversion | ΔTSTT day (veh·h) | ΔTSTT 08-13 / baseline | Source road Δtt 08-10 (s) | Alternative edges Δtt 08-10 (s) | Recovery after 10:00 (min) | Conservation residual |
|---|---|---|---|---|---|---|---|---|
| NIP003 | `5612405821_6897347988_0` | 30 % | -7.1 | -7.2 / 4103 | -39.68 | 0.06 | 0 | 2.0e-10 |
| NIP007 | `5612405821_6897347988_0` | 100 % | -15.2 | -15.2 / 4103 | -80.51 | 0.07 | 0 | 8.7e-11 |
| NIP010 | `9993222692_6904724173_0` | 30 % | -803.1 | -795.9 / 5758 | -0.01 | -12.02 | 200 | 2.5e-10 |
| NIP014 | `9993222692_6904724173_0` | 100 % | -1626.4 | -1612.2 / 5758 | -80.21 | -22.50 | 245 | 1.1e-10 |
| NIP017 | `6559203596_6897542531_0` | 30 % | 27.6 | 27.0 / 4092 | -7.87 | 0.25 | 100 | 1.5e-10 |
| NIP021 | `6559203596_6897542531_0` | 100 % | 207.2 | 188.1 / 4092 | -25.10 | 1.60 | 250 | 2.1e-10 |

Reading: on `9993222692_6904724173_0` (54.6 m, 3 lanes, jam storage 23.4 veh) the incident fills the road (queue 22.1 veh in both runs), so a 30 % diversion does not change its own travel time but removes spillback upstream; only a 100 % diversion clears it. On `6559203596_6897542531_0` (212.6 m trunk, 2 lanes) diverting increases the network total because the alternatives slow down; on `5612405821_6897347988_0` the source road clears (−40 to −81 s) with a small network gain. The pilot shows that the data and the matched-pair design produce interpretable deltas of both signs; it is a fixed-share diversion on one day, not an evaluation of strategies D-F, and no conclusion about TransitIQ's benefit should be drawn from it.

**Emergency probe pilot** (v2.1): 50 requests, 34 served, 16 unreachable; median normal ETA 155 s, median emergency-aware ETA 155 s (aware route faster in 12% of served requests); hypothetical signal-priority bound 100 s. Passive probe: travel times of the stored aggregate traffic state, no feedback of the vehicle on traffic. The signal-priority figure is an upper bound (signal delay removed), not an evaluated policy. Fields left empty until E2/E3 are implemented: priority_eta, additional_network_delay, additional_queue, recovery_time.
