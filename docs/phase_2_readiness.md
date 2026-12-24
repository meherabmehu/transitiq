# Phase 2 readiness assessment (end of Phase 1.6)

**Recommendation: GO FOR PHASE 2 WITH DOCUMENTED LIMITATIONS.**

The datasets are complete, validated, reproducible and documented well enough to build the backend, the routing and
prediction services and the evaluation on them. They are synthetic and weakly calibrated, so the limitations below must be
carried into the product and the presentation. None of them blocks implementation; several limit what the results may claim.

## 1. Readiness by dimension

These are separate questions; a "yes" in one does not imply the others.

| Dimension | Status | Evidence |
|---|---|---|
| Dataset structural validity | **Ready.** V2 and V2.1: 47/47 validation checks; Phase 1.6 dataset tests pass | `datasets/validation/v2_1/`, `datasets/validation/v2_1/test_results.txt` |
| Simulator correctness (internal) | **Ready.** Vehicle conservation residual about 10⁻⁸; trip accounting closes for V2 and V2.1; no deleted vehicles; 10 s substep within 2-7 % of 5 s; edge travel time within 1.7 % (median) of vehicle cohort times | [audits/trip_accounting_reconciliation.md](audits/trip_accounting_reconciliation.md), [final_calibration_report.md §5-6](final_calibration_report.md) |
| Reproducibility | **Ready.** Full 30-day V2 regeneration: 13 of 14 files byte-identical and equal to the manifest SHA-256; V2.1 day-1 determinism; environment pinned in `requirements-lock.txt` | [audits/final_data_quality_audit.md §7](audits/final_data_quality_audit.md) |
| Calibration quality | **Limited.** Speeds close to DhaTraX (simulated median 7.5 km/h against 5.2-6.9 km/h per site); flow about 15 % of observed (11-18 % per site); 3 approaches, one day each | [final_calibration_report.md](final_calibration_report.md) |
| Real-world validity | **Not established.** All traffic is synthetic; no independent holdout exists | [audits/traffic_measurement_verification.md §5](audits/traffic_measurement_verification.md) |
| ML readiness | **Structurally ready.** 34 documented columns, operational and simulator sets frozen, 11/12 leakage checks pass and 1 is handled by exclusion, chronological splits with a 30-min gap, frozen baselines. Synthetic accuracy is optimistic (signal-cycle aliasing, Issue 13) | [ml/ml_dataset_readiness.md](ml/ml_dataset_readiness.md) |
| Scenario readiness | **Ready for implementation.** 20 scenarios with inputs, matched-pair designs, 150 incidents, 80 diversions, 2,000 emergency requests; network-impact and emergency-probe pilots run | [scenario_catalog.md](scenario_catalog.md) |
| Production readiness | **Not applicable yet.** Nothing in the application layer exists in this branch; the backend foundation is a separate Phase 2A branch | - |

## 2. What Phase 2 can rely on

* One entry point: `datasets/dataset_registry.json` (application, ML and simulation datasets: V2.1) and the handoff guide
  [phase_2_handoff.md](phase_2_handoff.md).
* Stable identifiers: `road_id = "{u}_{v}_{key}"`, `sim_edge_index` 0-516, OSM node ids; traffic rows ordered
  `interval × 517 + sim_edge_index` (tested).
* A derived network with restriction-aware alternatives between the true OD endpoints, OD connectivity, criticality,
  dependencies and bottlenecks.
* Measured loading costs: every static table loads in under 0.01 s; the full 30-day history with 10 columns needs
  306 MB and 0.18 s ([final_dataset_inventory.md](final_dataset_inventory.md)).

## 3. Limitations Phase 2 must carry

| Limitation | Consequence for Phase 2 |
|---|---|
| Synthetic observations; calibration on 3 approaches; no holdout | Label all results "simulated"; never present synthetic accuracy or travel-time savings as real-world measurements |
| Flow about 15 % of observed | No absolute flow claims; show flows relative to capacity |
| Assumed signal timing, 18 of 30 controlled clusters without an OSM signal | Mark signals as assumed; E3 results depend on them |
| Weak daytime peak (peak/midday ratio about 1.0) | Peak-hour strategy gains will look small; report by period |
| Gridlock above about 0.6 × V1 demand | Keep stress scenarios within the tested range; report infeasible runs as such |
| Travel time biased while queues grow (+14 %) or recover (−6 %) | Use the probe (cohort) method for ETAs in evaluation |
| Signal-cycle aliasing in 5-min aggregates | Compare models with the target-time same-slot baseline; report signal-controlled and congested subsets |
| Turn restrictions thin (1 relation on the simulated network); 6 generator paths use a prohibited movement | Router must skip flagged paths; state which graph a response used |
| Instant incident knowledge in features | Incident-period accuracy is optimistic |
| Emergency evaluation is a passive probe | E2/E3 effects on other traffic need the active simulation in Phase 2 |

## 4. Not a condition for starting Phase 2

* Better real-world calibration needs data that does not exist openly for the area (more camera sites, counts, signal
  plans). It is a research limitation, not an implementation blocker.
* A later engine version could randomise daily signal offsets to remove the aliasing; it would need recalibration and is
  not required for Phase 2.

Phase 2B (prediction, routing strategies A-F, E1-E3, optimisation) requires separate authorisation.
