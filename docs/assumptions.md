# Assumptions, Estimated Parameters and Uncertainty

Every value below is a configurable entry in [`config/data_pipeline.yaml`](../config/data_pipeline.yaml). **None is a calibrated Dhaka parameter** unless the "Evidence" column names a measurement. The only Dhaka measurement used is DhaTraX (see [dataset_sources.md](dataset_sources.md)).

## 1. Road attributes

| Parameter | Value | Evidence / rationale | Uncertainty | Sensitivity plan |
|---|---|---|---|---|
| Free-flow speed by class (km/h) | trunk 40, primary 35, secondary 30, tertiary 25, unclassified 20, residential 18, living street 10; links x 0.8; capped by OSM `maxspeed` | DhaTraX 85th-percentile speeds at 06:00 (low flow): 25.8-41.7 km/h at three arterial sites, consistent with 30-40 km/h on major roads | ±25 % | Re-run generator at 0.8 / 1.2 x |
| Directional lanes when OSM `lanes` missing | trunk 3, primary 3, secondary 2, tertiary 1, residential 1 | Typical Dhaka arterial cross-sections (assumption); OSM `lanes` covers 13.4 % of edges | ±1 lane | Capacity sensitivity covers it |
| Two-way OSM `lanes` | per direction = ceil(lanes / 2) | OSM tagging convention (`lanes` = total) | Asymmetric roads mis-split | - |
| Capacity per lane (veh/h/lane, mixed traffic incl. intersection friction) | trunk 900, primary 800, secondary 700, tertiary 600, unclassified 500, residential 450; links x 0.8 | DhaTraX median flows of 1,400-2,550 veh/h per approach at congested sites (≈ 600-850 veh/h/lane for 3-lane approaches); well below HCM base saturation flow because of mixed traffic and manual junction control | ±25 % | P1 experiment: capacity x {0.75, 1.0, 1.25} |
| Jam spacing | 7.0 m per vehicle | Mixed fleet with many motorcycles/CNGs (assumption) | ±2 m | Storage multiplier test |
| Storage multiplier | 2.0 x physical storage | Represents queue space on side streets/junction boxes; 1.0 caused network-wide gridlock in calibration runs | High | Values 1-6 were tested during calibration |
| Storage floor | ≥ 60 s of discharge capacity and ≥ 1.5 substeps | Numerical: 148 of 517 simulation edges are shorter than 20 m and would otherwise act as artificial bottlenecks | Numerical | - |
| BPR α, β | 0.15, 4 | BPR (1964) defaults; **not calibrated** for Dhaka | High | Phase 5 sensitivity: α ∈ {0.15, 0.5, 1.0}, β ∈ {2, 4, 6} |

Unit consistency: capacity veh/h -> per substep = capacity x dt / 3600; per 5-min interval = capacity / 12. Speed km/h -> m/s = / 3.6. All lengths are in metres, all times in seconds.

## 2. Demand

| Assumption | Value | Notes |
|---|---|---|
| Zones | 18 internal (k-means of simulation nodes) + 8 gateways (boundary sectors) | Not real traffic analysis zones |
| Loading | up to 3 high-capacity loading nodes per zone, rotated across OD pairs | Avoids single-node bottlenecks (found during calibration) |
| Zone weights | sqrt(1 + OSM POI/land-use counts) for production (residential, hubs) and attraction (commercial, education, health, hubs) | Proxy for activity, not trip counts |
| Base daily trips | 130,000 (weekday, within the subnetwork) | Selected by `calibrate_demand.py`: highest feasible level (≤ 3 % diverted, ≤ 1 % still waiting at midnight); 145k already violates constraints |
| Hourly profile | very low 00-06, rise 06-08, AM peak 08-11, moderate 11-16, PM peak 16-20, decline 20-22, low 22-24 | Initial scenario assumption (from the brief), **not observed** |
| Weekend | Friday, Saturday; volume x 0.75, flatter profile | Configurable |
| Directional peak bias | 65 % of peak internal trips follow residential->commercial (AM) / reverse (PM) | Assumption |
| External share | 35 % of trips have a gateway end | Assumption |
| Day-to-day variation | lognormal multiplier, σ = 0.06, AR(1) ρ = 0.5 | Assumption |
| Special events / surges | 10 % of days each; x2.5 attraction / x2.0 production for 1-4 h | Assumption |
| Arrivals | Poisson per OD per 5-min interval | Standard |

## 3. Route choice in the data generator (baseline drivers)

* Candidates: up to K = 4 diverse paths per OD (Yen candidates, overlap ≤ 80 %, detour ≤ 1.6 x).
* 20 % habitual drivers always take the free-flow shortest path. The other 80 % follow a logit model with θ = 0.8 per minute on travel times **lagged by one interval** (information delay).
* Closures are known to drivers while active; waiting vehicles are re-split; vehicles whose next edge is closed **divert off-network** (counted).

## 4. Traffic dynamics (queue model)

* Substep 30 s, reporting interval 5 min. Simulation starts from an empty network at 00:00 on 2026-09-01; the low night demand acts as warm-up.
* Running vehicles reach the queue with a first-order lag. Running speed falls with density: v/v_f = 1 - 0.5 (k/k_storage)^2.
* Queues discharge at effective capacity. Entry is limited by free storage (spillback). Unused discharge is re-offered to vehicles whose next edge has space (multi-lane relaxation).
* Gridlock release: if a full edge discharges < 10 % of capacity for 10 min, its queue diverts off-network (counted).
* Measured edge travel time = running time + mean queue / outflow rate (Little's-law style), capped at 3,600 s.

## 5. Incidents, weather, observations

| Item | Value | Basis |
|---|---|---|
| Incident rate | Poisson, 3 per day between 06:00-23:00, on edges ≥ 30 m weighted by length x capacity | Assumption |
| Types (prob., capacity multiplier, median duration) | minor accident (0.45, 0.6, 25 min), major accident (0.15, 0.3, 50 min), breakdown (0.25, 0.7, 20 min), road works (0.10, 0.5, 180 min, known in advance), closure (0.05, 0.0, 60 min); lognormal σ = 0.5, clipped 10-480 min | Assumption |
| Rain | 30 % of days, one 1-4 h episode; heavy (35 %) 4-30 mm/h: capacity x 0.86, speed x 0.90; light 0.5-4 mm/h: x 0.95 / x 0.95 | Heavy-rain capacity factor ≈ HCM (≈ 14 % reduction); Dhaka waterlogging not modelled |
| Synthetic calendar | 2026-09-01 to 2026-09-30, Asia/Dhaka | Not real dates of observation |
| Missing observations | 1.5 % random + 1 % chance per road-day of a 30-120 min outage | Assumption |
| Sensor noise | speed CV 3 %, count CV 5 % | Assumption |

## 6. Known effects of these assumptions (measured)

* With the selected demand, **97.8 %** of observed edge-intervals are free-flowing (congestion level 0) and **1.85 %** severe. Weekday 08-11 observed speeds have median 33.7 km/h (p5 23.2). Congestion concentrates in queues at junction bottlenecks: 33 % of daytime vehicle-time is spent queued in the calibration run.
* DhaTraX busy-approach speeds (median 11.4 km/h) are **lower** than simulated long-link speeds. Higher demand levels push the model into gridlock before link speeds fall that low, so the synthetic data under-represents Dhaka's widespread slow-moving traffic.
* Recommended P1 follow-up: calibrate class free-flow speeds and per-lane capacities jointly against DhaTraX (and any additional observations), and re-run the sensitivity grid above.

## 7. Phase 1.5: corrections and V2 assumptions

Sections 1–6 describe V1 and stay valid for `--version v1`. The Phase 1.5 audit corrected two V1 statements:

- The V1 travel time does **not** reflect the time vehicles spend in the network. Its running-time term ignores the
  one-edge-per-substep holding. The V1 controlled network speed is 8.6 km/h, against a reported 34 km/h
  (`docs/audits/gridlock_root_cause.md`).
- The 11.4 km/h DhaTraX figure in §6 is a median **spot** speed. The comparable space-mean speed is 5.95 km/h
  (`docs/audits/dhatrax_verification.md`).

V2 parameters (`config/data_pipeline_v2.yaml`; values not listed are inherited from V1). Classes: observed, research-derived,
estimated, experimental assumption, calibrated.

| Parameter | V2 value | Class | Basis / test |
|---|---|---|---|
| substep | 10 s | experimental assumption | timestep test: 5 s vs 10 s within 1–6 % |
| storage | physical (length × lanes ÷ 7 m); floor one substep of discharge; multiplier 1.0 | estimated / numerical minimum | the V1 2× multiplier and 60 s floor removed; a 2-substep floor rejected (timestep-dependent) |
| junction connector | edge < 25 m: zero storage, crossed in the same substep | experimental assumption | OSM dual-carriageway geometry (180 edges) |
| signal locations | 22 approaches with an OSM `traffic_signals` tag; 51 inferred (≥ 3 major approaches) | observed (OSM tag) / inferred | inferred approaches labelled `potentially_signalized` |
| signal cycle | 240 s, single approach per phase (≤ 4 phases), 4 s lost time per phase, equal split, fixed random offsets | research-derived range (DHUTS ~190–285 s), value calibrated | 120 / 180 / 240 s tested |
| saturation flow | trunk 1,900, primary 1,800, secondary 1,700, default 1,500 veh/h/lane | estimated (HCM-type; ~1 PCU per average vehicle) | ±10 % tested; ±25 % uncertainty band |
| unsignalized approach / midblock factor | 0.75 / 0.85 of saturation flow | experimental assumption | — |
| vehicle deletion | none; stuck forcing after 3 min, ≤ 30 % of discharge | experimental assumption (MATSim-type stuck time) | conservation residual 0 |
| demand level | 65,000 trips/day (0.5 × V1) | calibrated | DhaTraX approach speeds; feasibility ≤ 1 % unfinished |
| congestion classes | 0.75 / 0.50 / 0.30 / 0.15 of free-flow speed, plus closed and unknown | experimental assumption | not calibrated to a Dhaka definition |
| mixed traffic | average vehicle ≈ 1 PCU (DhaTraX mix with RHD PCU values ≈ 0.9–1.0) | estimated | full multi-class model deferred |
