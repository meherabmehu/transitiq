# Phase 1.5 completion report

Phase 1.5 covered dataset work only: auditing the Phase 1 (V1) dataset, diagnosing its gridlock behaviour, building and
calibrating a corrected generator (V2), generating V2, and comparing the two. No backend, frontend, production
routing or model training was started. Phase 2 has not begun.

All traffic values in both datasets are SIMULATED. DhaTraX values are OBSERVED, from 3 camera approaches on 3 single days.

## 1. Summary

| item | result |
|---|---|
| V1 | preserved unchanged (39 files; SHA-256 re-checked: 0 changed). Regenerating V1 traffic with the Phase 1.5 code reproduces all 8 traffic files byte for byte |
| main V1 defect | V1's congestion was a numerical artefact of its engine. It ignored the time vehicles were held between 30 s updates, which built phantom queues, origin backlogs and 2,217 deleted vehicles. At the same time it reported sensor speeds of about 34 km/h (`docs/audits/gridlock_root_cause.md`) |
| V2 | new engine without vehicle deletion, junction connectors and fixed-time signals; calibrated against DhaTraX approach speeds |
| V2 validation | 47 checks, 0 failed (`datasets/validation/v2/quality_report.md`) |
| tests | 41 passed, 0 failed, 0 skipped (`datasets/validation/v2/test_results.txt`) |
| recommendation | adopt V2 with documented limitations (§7); V1 stays reproducible and is still the default of `prepare_data.py` |

## 2. Corrections made during Phase 1.5

| # | issue | severity | correction | regression test |
|---|---|---|---|---|
| 1 | V1 engine: holding time ignored, phantom queues, gridlock deletion (2,217 vehicles in 30 days) | critical | V2 engine (`queue_model_v2.py`): 10 s substeps, ring-buffer running time, stuck forcing instead of deletion | `test_v2_never_deletes_vehicles_under_overload`, `test_v2_edge_and_network_conservation`, `test_v2_timestep_consistency_on_toy` |
| 2 | sub-25 m edges (180 of 517) given storage and full update latency | high | junction connectors with zero storage, passed in the same substep | `test_v2_junction_connector_has_zero_storage_and_passes_flow` |
| 3 | no intersection delay | high | fixed-time signals on 22 OSM-signalized and 51 inferred approaches; delay decomposed into running + signal + queue | `test_v2_signal_discharges_only_during_green`; decomposition check in `validate_v2.py` |
| 4 | V1 travel time inconsistent with the vehicles carried | high | Little's-law travel time; separate ground-truth columns | `validate_v2.py` (true tt ≥ free-flow; decomposition) |
| 5 | V1 congestion label almost constant (97.8 % free) | medium | five-class label plus closed/unknown, for observed and true speed | `validate_v2.py` (labels valid; every class in every split) |
| 6 | V2 storage floor of 2 substeps made results depend on the timestep | medium | floor of 1 substep (found during calibration; the run with floor 2 was stopped and discarded) | `test_v2_timestep_consistency_on_toy` |
| 7 | V2 validator: conservation tolerance 1e-3 was below the 3-decimal storage rounding (residuals 0.0020 and 0.0010 on 4.47 M rows) | check defect | tolerance set to the rounding bound: 5 × 0.0005 and 3 × 0.0005, plus float32 slack | engine conservation at full precision in `tests/test_queue_model_v2.py` |
| 8 | V2 validator: missingness read from `data_quality_flag`, which says `road_closed` on a closed road whose sensor is also missing (1 row) | check defect | read from the sensor mask (`queue_length_vehicles` is NaN) | `validate_v2.py` |
| 9 | Phase 1 docs: outage wording and the 31/7 feature/target counts (keys included) | low | corrected in `docs/audits/` | — |

Corrections 7 and 8 changed the validator, not the data. Both are explained in comments in `scripts/validation/validate_v2.py`.

## 3. Key measured results

| quantity | V1 | V2 | DhaTraX (observed) |
|---|---|---|---|
| comparable approach speed, median (weekday 07–19) | 35.5 km/h | 7.5 km/h | 5.95 km/h (q/k) |
| comparable approach flow, median | 612 veh/h | 264 veh/h | 1,776 veh/h |
| network space-mean speed 07–19 | 9.2 km/h (artefact) | 17.4 km/h | — |
| vehicles deleted | 2,217 | 0 | — |
| days not recovered by midnight | 8 / 30 | 0 / 30 | — |
| severe share (V1 definition) | 1.8 % | 13.3 % | — |
| 15-min persistence MAE (test) | 1.21 km/h | 1.64 km/h | — |

Details: `docs/dataset_v1_vs_v2.md` and `docs/calibration_report.md`.

## 4. Readiness assessment

Each dimension is rated separately:

| dimension | rating | evidence |
|---|---|---|
| structural correctness | READY | 47/47 V2 checks; no duplicates; complete 517 × 8,640 grid; manifests with SHA-256 |
| traffic physics validity | READY WITH LIMITATIONS | conservation (max network residual 3.9 × 10⁻⁸), no deletion, nightly recovery, capacity-limited discharge. Fluid model; fixed-time signals; about 5 % timestep sensitivity between 5 s and 10 s |
| statistical plausibility | READY WITH LIMITATIONS | approach speed close to DhaTraX; all congestion classes populated. Speed on signalized approaches does not vary with time of day |
| real-world calibration | NOT READY | 1 observed source covering 3 approaches; flow is 15 % of observed; no independent holdout; night, weekend and midblock roads uncalibrated |
| ML readiness | READY WITH LIMITATIONS | 32 features and 7 targets with no leakage; chronological split verified; weak temporal signal; privileged queue feature; 2 derived targets |
| simulation readiness | READY WITH LIMITATIONS | deterministic engine, about 30 s per simulated day; bistable near capacity; demand at 0.5× of V1 |

| activity | rating | evidence and limitations |
|---|---|---|
| 1. backend data integration | READY | parquet tables, manifests, data dictionary (`datasets/synthetic/v2/data_dictionary.json`) and samples. Three large files are local-only and are rebuilt with one command |
| 2. road graph loading | READY | `road_edges`/`road_nodes` parquet; 517-edge simulation network, strongly connected |
| 3. shortest route | READY WITH LIMITATIONS | per-interval edge travel times exist. No turn restrictions or turn delays beyond the approach signal delay |
| 4. alternative routes | READY WITH LIMITATIONS | `candidate_paths` (up to 4 per OD). 119 of 650 OD pairs have only one path; rank-1/rank-2 overlap is 0.68 in the small window |
| 5. traffic prediction training | READY WITH LIMITATIONS | leakage-safe features and targets. Temporal signal weak (hour features ρ ≤ 0.004). Results apply to simulated data only |
| 6. dynamic simulation | READY WITH LIMITATIONS | the V2 engine is conserving and deterministic, so it can be stepped interval by interval. Near-capacity bistability |
| 7. coordinated optimisation | READY WITH LIMITATIONS | the network has slack except on signalized approaches, and route diversity is limited (activity 4). Gains will be bounded by the topology |
| 8. fairness-aware routing | READY WITH LIMITATIONS | per-OD alternatives and travel times are available; the same diversity limit applies |
| 9. incident management | READY WITH LIMITATIONS | the V2 engine handles closures and reopening (tested); 88 incidents in V2. The 12 scenario files have only been smoke-run on V1. 65 edges disconnect zone pairs when closed |
| 10. performance evaluation | READY WITH LIMITATIONS | metrics and baselines are defined. Evaluation is against the simulator only, with no real holdout |
| 11. digital twin visualisation | READY WITH LIMITATIONS | geometry (`sim_edges.geojson`) and per-interval state. 180 connector edges are under 25 m and always free |
| 12. hackathon demo | READY WITH LIMITATIONS | everything must be presented as simulated. DhaTraX is shown only as the calibration reference |

## 5. Acceptance checklist (prompt §28)

| item | status | evidence or explanation |
|---|---|---|
| Existing repository inspected | done | baseline `af39fd6` on `main`, remote `origin` |
| V1 dataset preserved | done | V1 files untouched; V2 written to `datasets/synthetic/v2/` |
| V1 baseline commit recorded | done | `docs/phase_1_5_plan.md`, `datasets/manifests/v1_baseline_manifest.json` |
| V1 dataset checksums recorded | done | 39 files, SHA-256; `record_v1_baseline.py --check`: 0 changed |
| Original dataset generation verified | done | V1 traffic regenerated with the Phase 1.5 code: all 8 parquet files byte-identical to the baseline checksums (`docs/reproducibility.md`) |
| Structural audit completed | done | `datasets/validation/v1/*`, `docs/audits/phase1_dataset_audit.md` |
| Statistical audit completed | done | `statistical_summary.json` (V1 and V2) |
| GIS audit completed | done | `docs/audits/road_network_audit.md` and figures |
| DhaTraX source and statistics verified | done | `docs/audits/dhatrax_verification.md` |
| Real versus synthetic comparisons made comparable | done | same quantity (space-mean speed q/k), same road type, weekday 07–19 (`compare_versions.py`) |
| Additional calibration research completed | done | `docs/research/traffic_calibration_sources.md` |
| Traffic unit conversions verified | done | `docs/audits/dhatrax_verification.md` (q/k vs spot speed, veh/h) |
| Gridlock failure reproduced or documented | done | `docs/audits/gridlock_root_cause.md` |
| Gridlock root cause investigated | done | controlled timestep and demand sweeps plus ablation |
| Confirmed generator defects corrected | done | §2 |
| Vehicle conservation verified | done | tests plus a per-edge and network check on all 4.47 M V2 rows |
| Road capacity behaviour verified | done | `test_v2_discharge_respects_capacity_with_fractional_rates`, `test_v2_queue_grows_at_demand_minus_capacity` |
| Queue handling verified | done | spillback, merge and drain tests |
| Boundary entry and exit behaviour verified | partial | entry and exit are verified through conservation accounting (generated = completed + in network + waiting + unserved + diverted) and the unserved-destination test. Gateway entry capacity is not modelled separately |
| Intersection delay modelling evaluated | done | signals implemented; ablation C vs D |
| Mixed traffic modelling evaluated | evaluated, not implemented | the only published class mix is DhaTraX counts at 3 sites. Class-specific behaviour would need invented parameters, so an average PCU vehicle is kept (`docs/dataset_limitations.md` §3) |
| Demand distribution audited | done | `datasets/validation/v1/demand_audit.json` |
| Calibration experiments executed | done | 27 runs (`calibration_runs.csv`) |
| Parameter selection justified | done | `docs/calibration_report.md` (score, feasibility rule, seeds, leave-one-site-out) |
| Congestion classification audited | done | `docs/dataset_v1_vs_v2.md` §5 |
| Sensor noise handling audited | done | `docs/dataset_v1_vs_v2.md` §6 |
| Missing data handling audited | done | `docs/dataset_v1_vs_v2.md` §6; observation-age check |
| Feature leakage audit completed | done | `docs/audits/feature_leakage_audit.md` (V1 and V2) |
| Target alignment verified | done | 9 target checks in `validate_v2.py` |
| Chronological split verified | done | 5 split checks |
| V2 dataset generated | done | 4,466,880 × 49, 905 s |
| V1 versus V2 comparison completed | done | `docs/dataset_v1_vs_v2.md`, 12 charts |
| Regression tests executed | done | 41 passed |
| Dataset reproducibility verified | done | same seed reproduces V2 day 1 exactly; a different seed differs by 20 % in outflow; V1 checksums unchanged |
| Dataset manifests generated | done | `datasets/synthetic/v2/dataset_manifest.json` (SHA-256, rows, columns, licence, command, seed, config hash, code revision) |
| Documentation updated | done | `docs/` (see `docs/phase_1_5_plan.md`) |
| plan.md updated | done | `plan.md` §63 |
| Appropriate Git commits created | done | milestone commits on `main` |
| GitHub synchronisation verified when available | done | pushed to `origin/main` with a normal push; local and remote heads compared |
| Final readiness assessment completed | done | §4 |

## 6. Remaining limitations

See `docs/dataset_limitations.md`. The most important:

1. **Observed coverage.** One open dataset: 3 signalized approaches on 3 days, camera positions unpublished, and its
   measurement error not validated.
2. **Flow gap.** Simulated approach flows are 15 % of the observed level. Raising demand gridlocks the signalized
   network, and raising capacity raises speed far above the observed level.
3. **Static signal delay.** Signalized approaches are equally slow at night and at the peaks.
4. **Estimated parameters.** Capacities, free-flow speeds, signal locations (51 of 73 inferred) and signal timings are
   estimated, not observed.
5. **Geography.** About 54 km of directed roads around Tejgaon and Farmgate. The rest of the city is represented by
   gateway zones.

## 7. Recommendation

**Adopt V2, with the documented limitations, for Phase 2 development.**

V2 fixes every confirmed V1 correctness defect:

- vehicle deletion: 2,217 in V1 → 0 in V2
- unrecovered days: 8 in V1 → 0 in V2
- travel times inconsistent with the vehicles carried
- an almost constant label

It moves the DhaTraX-comparable approach speed from 35.5 to 7.5 km/h (observed 5.95), and it passes all validation
checks.

Its open problems are calibration and model-structure limits: the flow level, and the time-of-day pattern on
signalized approaches. They are not errors in the generated data. All results produced on V2 must be described as
simulated.
