# Phase 2B experiments: strategies A-F, network impact, emergency E1-E3

All results here are **simulation results** of the synthetic V2.1 network and demand in the aggregate fluid queue engine
(`scripts/generation/queue_model_v2.py`, V2.1 configuration). They are not Dhaka measurements.

Run from the repository root (Windows, Git Bash):

```bash
export PYTHONIOENCODING=utf-8
PY=".venv/Scripts/python.exe -X utf8"
$PY experiments/phase2b/run_matrix.py --families main,adoption,q5,q4,stress,delay --workers 3   # strategy matrix
$PY experiments/phase2b/run_matrix.py --families vdf --workers 3                                # VDF sensitivity
$PY experiments/phase2b/run_matrix.py --families q5real --workers 1                             # residual-profile forecast error conditions
$PY experiments/phase2b/impact.py --pairs --seeds 42                                            # 70 network-impact pairs
$PY experiments/phase2b/impact.py --demo                                                        # one assess_diversion call, timed
$PY experiments/phase2b/emergency.py --s18 10                                                   # E1/E2/E3 (50 pair requests + 10 S18)
$PY experiments/phase2b/analyze.py                                                              # tables, evaluation_summary.json, charts
cd backend && ../.venv/Scripts/python.exe -m pytest tests/test_intelligence.py -q                # assignment-core unit tests
```

The first call builds a cache (canonical `Setup`, same-slot historical profile) in `%TEMP%/transitiq_phase2b_cache`
(override with `PHASE2B_CACHE`). Jobs that already have a CSV in `results/runs/` are skipped, so the matrix can be resumed.

## Files

| file | content |
|---|---|
| `core.py` | legal route sets, `StrategyEngine` (QueueModelV2 subclass), online predictor, demand draws, paired runs, metrics |
| `run_matrix.py` | experiment families (job = scenario x seed x demand, all variants share warm-up, demand draws and incidents) |
| `impact.py` | `assess_diversion(source_road_id, diversion_pct, start_interval, duration_intervals, seed) -> dict`, batch of the 70 pairs |
| `emergency.py` | active-engine probes E1/E2/E3 with simulated signal priority (`PriorityEngine`) |
| `analyze.py` | aggregation, paired bootstrap CIs, `results/evaluation_summary.json`, charts |
| `results/runs/*.csv` | one row per (job, variant); `*_series.csv` veh.h per 5-min interval (main and stress families) |
| `results/all_runs.csv`, `summary_by_variant.csv`, `paired_differences.csv`, `q4_pareto.csv`, `q5_prediction_error.csv` | aggregates |
| `results/network_impact_pairs_results.csv`, `results/emergency_results.csv`, `results/emergency_series.csv` | impact / emergency |
| `results/evaluation_summary.json` | list of `{scenario_id, strategy, metric, mean, sd, n_seeds, ci95}` for the backend API |
| `charts/*.png` | figures used in the reports |

## Protocol (short)

* Network/zones/OD/candidate paths: canonical V2.1 `Setup` (seed 42). Demand: Poisson draws identical to
  `sim_harness.simulate` in controlled mode (no random incidents, rain or events), weekday 2026-09-01, demand multiplier
  1.0 = canonical V2.1 demand (65,000 trips/day = 0.5 x V1). Stress tests 1.1 / 1.2 (= 0.55 / 0.6 x V1) are labelled.
* 00:00-06:00 canonical warm-up (one snapshot shared by all variants of a job); strategies active from 06:00; metrics
  07:00-13:00; demand stops at 12:00; drain-down 12:00-13:00. Unfinished trips at 13:00 get their remaining free-flow time.
* Adoption share alpha of every OD's demand (fluid model: the cohort split of `adoption_profiles.json` reduces to a share)
  follows the strategy over **legal** routes (1,674 legal canonical candidate paths + 251 legal penalty alternatives from
  `alternative_paths.parquet`); the rest keeps the canonical logit + habitual choice over the canonical 1,680 paths
  (including the 6 with a prohibited movement). 0 % adoption reproduces the canonical engine exactly (max |delta veh.h| = 0.0
  per interval, checked for S06 seed 42).
* Strategies see the lagged edge travel times of the previous interval (`last_tt`; S06 delay family: 1/3/6 intervals older).
  C/E/F use the online predictor in `core.Predictor` with injected error sigma (Q5).
