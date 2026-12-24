# Gridlock root-cause diagnosis

- Scripts: `scripts/diagnostics/sim_harness.py` and `scripts/diagnostics/gridlock_experiments.py`.
- Evidence: `datasets/calibration/experiments/gridlock_baseline.csv` (35 runs), `gridlock_diagnostics.json` and
  `gridlock_timeseries.parquet`.
- Charts: `datasets/calibration/comparisons/charts/gridlock_*.png`.
- Every run is a **controlled synthetic weekday** (seed 42; no random incidents, rain or demand events). Runs differ only in the
  tested parameter. The demand multiplier scales the V1 level of 130,000 trips/day.

## 1. Symptoms in the V1 dataset

- The reported edge speeds are near free flow: median observed speed 34 km/h and speed ratio 0.995.
- The same simulator shows a heavily congested network. At demand 1.0 the network space-mean speed (VKT / VHT) is 8.6 km/h,
  in-network queues total 16,930 veh·h/day and 12,812 veh·h/day are spent waiting at origins (table 2).
- Above demand 1.1 the V1 "gridlock release" deletes vehicles: 712 at 1.1, 15,136 at 1.5 and 17,110 at 2.0.

## 2. V1 controlled experiments

| demand × | network speed 07–19 (km/h) | reported edge speed (km/h) | P95 trip (min) | queue veh·h | origin wait veh·h | vehicles deleted |
|---|---|---|---|---|---|---|
| 0.50 | 13.3 | 36.3 | 28 | 0 | 0 | 0 |
| 0.75 | 13.2 | 36.0 | 28 | 30 | 0 | 0 |
| 1.00 | 8.6 | 34.1 | 86 | 16,930 | 12,812 | 0 |
| 1.10 | 7.5 | 33.5 | 129 | 27,163 | 43,020 | 712 |
| 1.30 | 4.9 | 31.9 | 231 | 75,094 | 120,255 | 2,444 |
| 1.50 | 2.3 | 28.8 | 591 | 215,033 | 303,759 | 15,136 |
| 2.00 | 1.5 | 24.1 | 559 | 289,468 | 763,426 | 17,110 |

**Timestep sensitivity at demand 1.0 (V1).** The result should not depend on the internal substep, but it does:

| substep | network speed (km/h) | P95 trip (min) | origin wait veh·h | vehicles deleted |
|---|---|---|---|---|
| 60 s | 2.7 | 426 | 98,342 | 14,706 |
| 30 s (V1 setting) | 8.6 | 86 | 12,812 | 0 |
| 15 s | 12.3 | 71 | 8,168 | 0 |
| 10 s | 13.8 | 67 | 6,606 | 0 |
| 5 s | 15.3 | 63 | 5,076 | 0 |

The network speed changes by a factor of 5.6 between 60 s and 5 s and has not converged at 5 s. The reported edge speed stays
at 32–34 km/h throughout.

## 3. Root causes (confirmed)

1. **One-edge-per-substep transfer on a network of very short edges.**
   - A V1 cohort can advance at most one edge per substep.
   - 337 of 517 edges have free-flow times under 10 s, and 180 are shorter than 25 m. These are OSM dual-carriageway junction
     geometry (`docs/audits/road_network_audit.md`).
   - With a 30 s substep, a path of 30 short edges needs at least 15 minutes, even though its free-flow time is under 3
     minutes. The median ratio of experienced to free-flow time is 5.4 overall and 22 on edges under 20 m. This is a
     numerical artefact, and it explains the timestep dependence in table 2.
2. **Reported speed decoupled from the dynamics.**
   - The V1 edge time is a density-based running time, plus mean queue ÷ outflow.
   - The running-time term is the free-flow time scaled by a density factor (at most 2× at jam density). It is not the time
     cohorts are actually held, which is at least one full 30 s substep per edge.
   - Vehicles waiting at origins never appear in any edge.
   - The network therefore looks free-flowing in the data while its throughput is restricted.
3. **Storage inflation hid the problem.**
   - V1 multiplies physical storage by 2.0 and imposes a floor of 60 s of capacity per edge.
   - This removes most spillback, so queues pile up at the origins (outside the network), where no edge reports them.
4. **Vehicle deletion.**
   - The gridlock release removes queued vehicles from edges that are full and starved for 10 minutes.
   - The rule restores flow but violates the "never delete vehicles" requirement. It also produces conservation-consistent but
     physically meaningless throughput at high demand.

Defects 1 and 2 are generator errors. Defects 3 and 4 are parameter choices that compensated for them.

## 4. Fixes in V2 (`scripts/generation/queue_model_v2.py`)

| defect | V2 change |
|---|---|
| one edge per substep | **junction connectors**: edges under 25 m have zero storage and are crossed in the same substep (their nodes form one junction cluster); other edges use a **ring buffer** of cohorts with fractional running time, so paths are no longer limited by edge count |
| decoupled reporting | experienced travel time from **Little's law** per edge: (mean occupancy × interval + prior) ÷ (outflow + 1), shrunk towards free flow with one pseudo-vehicle; split into running time, signal delay and queue delay |
| junction delay missing | **explicit fixed-time signal cycles** at 22 OSM-signalized and 51 inferred approaches (180 s cycle, single-approach phases ordered by bearing, fixed random offsets); approaches discharge only during green |
| storage inflation | physical storage (length × lanes ÷ 7 m), multiplier 1.0, floor = one substep of discharge (numerical minimum) |
| vehicle deletion | removed; replaced by **stuck-vehicle forcing**: an edge blocked for 3 minutes pushes up to 30 % of its discharge into its full next edge (temporary box blocking); nothing is deleted |

## 5. V2 controlled experiments (`storage_floor_substeps = 1`, substep 10 s)

| demand × | network speed 07–19 (km/h) | P95 trip (min) | queue veh·h | origin wait veh·h | max standstill edges | unfinished at 24:00 | vehicles deleted |
|---|---|---|---|---|---|---|---|
| 0.40 | 21.9 | 19 | 2,901 | 0 | 0 | 112 | 0 |
| 0.45 | 21.4 | 19 | 3,477 | 0 | 0 | 150 | 0 |
| 0.50 | 20.6 | 22 | 4,716 | 0 | 1 | 160 | 0 |
| 0.55 | 14.9 | 52 | 11,310 | 35 | 8 | 202 | 0 |
| 0.60 | 9.1 | 161 | 29,895 | 574 | 22 | 1,301 | 0 |
| 0.70 | 3.9 | 510 | 98,038 | 21,360 | 91 | 13,718 | 0 |
| 0.80 | 1.2 | 1,011 | 229,895 | 174,140 | 240 | 49,988 | 0 |
| 1.00 | 0.8 | 1,139 | 290,879 | 380,998 | 253 | 78,789 | 0 |

- The vehicle conservation residual is 0 in every run.
- Above about 0.6× the V2 network collapses: completed trips fall from 76,326 at 0.6 to 50,623 at 1.0. This is the falling
  branch of the network fundamental diagram.
- The peak hourly completion rate is about 4,900–5,200 trips/h at 0.55–0.6×. Weekday peak-hour demand above that level,
  sustained for several hours, cannot be served.
- This is a genuine capacity limit of the configured network (signalized approaches at g/C ≈ 0.2), not a numerical deadlock.
  The timestep checks below confirm it.
- The first edges to reach standstill are on Bir Uttam Ziaur Rahman Road (trunk), Bijoy Sarani and Lake Road. These are the
  high-betweenness corridors of `road_network_audit.md`.
- In V1, 23 % of the edges with deleted vehicles were shorter than 25 m, the junction artefact. In V2, connectors have no
  storage and cannot block.

**V2 timestep sensitivity.**

| demand × | 30 s | 20 s | 10 s | 5 s |
|---|---|---|---|---|
| 0.50: network speed (km/h) | 14.5 | 17.8 | 20.6 | 21.7 |
| 0.60: network speed (km/h), floor 1 substep | — | 16.2 | 9.14 | 9.22 |
| 0.60: unfinished at 24:00, floor 1 substep | — | 259 | 1,301 | 1,311 |

- Between 10 s and 5 s, V2 changes by 6 % at 0.5× and by under 1 % at 0.6×.
- Coarser substeps of 20–30 s are not acceptable: they overstate the minimum running time of short edges and enlarge the
  numerical storage floor.
- V2 therefore uses 10 s, which takes about 30 s of runtime per simulated day.

**Storage-floor diagnosis (0.6×).**

- An earlier V2 setting used a floor of 2 substeps of discharge, which made storage depend on the timestep. With floors of
  2–4 substeps the result varied from 15.3 to 21.0 km/h across substeps of 5–20 s, and at 10 s the floor bound on 81 short
  edges.
- With the floor reduced to the one-substep numerical minimum, 5 s and 10 s agree (9.22 vs 9.14 km/h), so physical storage
  governs.
- The first calibration run used the inflated floor. It was stopped and re-run; its log is not used for any result.
- Near the tipping point the system is bistable. Small changes in the storage of 20–80 short approach edges decide whether a
  day tips into gridlock. This sensitivity is documented in `docs/dataset_limitations.md` and is not tuned away.

## 6. What was not done

- Demand was not lowered to "fix" gridlock. The demand level is calibrated jointly with signal and capacity parameters
  against DhaTraX (`docs/calibration_report.md`), and the uncalibrated demand of 1.0× is reported above as it is.
- No vehicles are deleted. Storage is not enlarged beyond the physical value plus the one-substep numerical minimum.
