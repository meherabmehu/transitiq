# Phase 2B scientific evaluation: routing strategies A-F, network impact, emergency E1-E3

**All results are simulation results** of the synthetic V2.1 network and demand in the aggregate fluid queue engine
(`scripts/generation/queue_model_v2.py`, configuration `config/data_pipeline_v2_1.yaml`). They are not Dhaka
measurements, flow is about 15 % of DhaTraX, and no result claims global optimality. Definitions (strategies, protocol,
metrics, H1-H6) are those of `docs/evaluation.md`; deviations are listed in section 2.4. Commands:
`experiments/phase2b/README.md`. Raw and aggregated results: `experiments/phase2b/results/` (`all_runs.csv`,
`summary_by_variant.csv`, `paired_differences.csv`, `q4_pareto.csv`, `q5_prediction_error.csv`,
`network_impact_pairs_results.csv`, `emergency_results.csv`, `evaluation_summary.json`); charts `experiments/phase2b/charts/`.

## 1. What was run

The stored strategy matrix contains **450 run rows** after adding q5real: 105 main, 96 adoption, 54 Q4, 54 Q5, 30 stress, 27 delay and 84 Q5 residual-error rows. These span S02, S06 and S07. The separate diversion study has 70 paired rows. The active emergency study has 60 request rows. The main comparison has 5 seeds and most other families have 3, with some variants having one seed as shown in the CSVs. There were zero failed run rows. The files are resumable and are listed in `experiments/phase2b/README.md`.

## 2. Protocol

### 2.1 Paired design

* Network, zones, OD pairs and candidate paths: canonical V2.1 `Setup` (seed 42). Demand: Poisson OD draws identical to
  `sim_harness.simulate` in controlled mode (no random incidents, rain, events), weekday 2026-09-01. Demand multiplier 1.0
  = canonical V2.1 (65,000 trips/day, 0.5 x V1); 1.1 and 1.2 (0.55 / 0.6 x V1) only as labelled stress tests.
* One job = (scenario, seed, demand). All variants of a job start from the same 06:00 snapshot of a canonical 00:00-06:00
  warm-up and use the same demand draws and incident schedule (common random numbers). Strategies are active from 06:00;
  06:00-07:00 is warm-up; metrics cover 07:00-13:00; no new trips after 12:00 (drain-down 12:00-13:00). Unfinished vehicles
  at 13:00 get their remaining free-flow time as a penalty (it was 0 in every run: all trips finished).
* The baseline ("0 % adoption") is the canonical engine: the strategy engine at 0 % reproduces `QueueModelV2` with the
  original path set exactly (max |Δ veh·h| per interval = 0.0, S06 seed 42).
* Adoption alpha: share of every OD pair's demand (the fluid equivalent of the nested cohort rule of
  `adoption_profiles.json`) that follows the strategy over legal routes; the rest keeps the canonical logit (theta 0.8/min)
  + 20 % habitual choice over the canonical candidate paths.
* Seeds: 42-46 for the main comparison (5), 42-44 for all other families (3). Mean ± sd over seeds; paired differences
  with a bootstrap 95 % CI over seeds (10,000 resamples; with 3-5 seeds the CI is coarse and is reported as such).

### 2.2 Scenarios (catalog ids)

| id | content | schedule (5-min grid) |
|---|---|---|
| S02 | morning rush (no incident) | - |
| S06 | major accident INC031, edge `2418163975_2999716282_0`, capacity x 0.24 | 10:20-12:00 (catalog 10:22 + 98 min, rounded) |
| S07 | complete closure INC051, edge `9734226782_12836355204_0` | 09:05-11:40 (catalog 09:04 + 158 min) |
| S11 | the 70 `network_impact_pairs` (10 source roads x 7 diversion shares) | 08:00-10:00 incident and diversion, recovery to 13:00 |
| S15 | adoption 0/25/50/75/100 % | as S02 / S06 |
| S16-S18 | emergency E1-E3, see `docs/emergency_intelligence_report.md` | per request |

Note: `docs/evaluation.md` §4 uses older scenario numbers (S04 accident, S05 closure, S11 adoption); this report uses the
final catalog ids (`datasets/scenarios/scenario_catalog.json`).

### 2.3 Metrics (fluid model)

TSTT = vehicle-hours on edges + vehicle-hours waiting at origins, 07:00-13:00, + unfinished penalty (veh·h). Trip times:
every departure cohort (OD path x 5-min interval) is traversed edge by edge on the time-dependent edge travel times of the
same run; mean / P50 / P95 are weighted by cohort size. Realised detour = cohort time / time of the decision-time fastest
legal route (current lagged travel times) re-traversed in the same run - 1; reported for all trips and for adopters;
violations = share with detour > 15 %; Gini of the extra time. Overloaded road duration = edge-intervals with v/c > 0.9 or
queue > 50 % of storage (connectors excluded), in edge·h. Secondary congestion = edges overloaded in the variant but not in
the matched 0 % run (incident edge excluded). Q3: load, v/c, queue on the "alternative edges" of the S06 incident (edges of
legal routes of affected OD pairs that avoid the incident edge and are not on any affected route).

### 2.4 Deviations from docs/evaluation.md (and why)

* Horizon 06:00-13:00 instead of 06:00-12:00 + up to 60 min: identical (drain-down = 12:00-13:00).
* Seeds: 5 for the main comparison, 3 elsewhere (run-time budget: ~25-40 s per variant on the shared 8-core machine).
* S03 (PM), S08 (rain), S10 (surge), S12 (sensor failure) not run; S13 (delayed information) run on S06 with delays 1/3/6
  intervals; S10/S14-style prediction error run as the sigma sweep on S02 and S06.
* Prediction for C/E/F is an online same-slot-profile predictor (section 3), not the Phase 4 ML models (not available to
  this workstream at run time).
* E2 uses current travel times (re-planned every 5 min), not predicted ones.

### 2.5 Residual-profile prediction-error extension (q5real)

The additional q5real family ran 84 variants across three independent simulation seeds on S06. Forecast perturbations use the saved residual-profile conditions for canonical, jitter, incident-aware, missing 20%, delayed 10 min, +15% bias, -15% bias and spatial correlation (rho 0.5), with and without a conservative fallback interval for jitter and spatial error. Across C/E/F, mean TSTT ranged from 4,269.5 veh·h (E with jitter plus fallback) to 4,445.1 veh·h (C with jitter), versus 4,303.4 veh·h for C canonical. Jitter without fallback increased C TSTT by 141.7 veh·h (3.3%) and mean prediction MAE was 6.73 s versus 5.01 s canonical. E with jitter fallback had 33.9 veh·h lower TSTT (0.8%) than E canonical in this three-seed sample. These are exploratory comparisons with coarse confidence from three seeds, and the fallback changes the uncertainty penalty as well as the error distribution. Full rows are in `experiments/phase2b/results/runs/q5real_S06_s*.csv` and aggregates in `summary_by_variant.csv`.
