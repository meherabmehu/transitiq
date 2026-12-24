# Development Roadmap

Deadline: **25 December 2026, 11:00 AM (Asia/Dhaka)**. Phase 1 ended on 24 December at about 10:30 Dhaka time, which leaves about **24 hours** (about 20 working hours once breaks are subtracted). The budget below assumes that time, with a feature freeze 3 hours before the deadline.

## Phases

| # | Phase | Deliverables | Est. (person-h) | Depends on | Exit criterion |
|---|---|---|---|---|---|
| 1 | Research, foundation, datasets | Network, synthetic data, features, scenarios, validation, docs | done | - | 49/49 checks, 18 tests pass |
| 2 | Road graph, backend foundation, routing engine | FastAPI app, graph service, `/api/health`, `/api/network`, `/api/routes` (time-dependent Dijkstra/A*, K alternatives) | 4 | 1 | API tests pass; closed edges never used |
| 3 | Vehicle simulation, traffic state | Wrap `queue_model.py` as a step-able live engine, state store, `/api/traffic`, incidents API, deterministic reset | 3 | 1 | 1 sim-hour runs in < 30 s; same seed gives the same state |
| 4 | Prediction model | Baselines + XGBoost for 5/15/30 min, saved model, `/api/predictions`, fallback chain | 4 | 1 | Test MAE reported against persistence (honestly, whatever the outcome) |
| 5 | Coordinated optimisation, fairness | Marginal-cost incremental assignment, anticipated load, detour cap, modes | 4 | 2, 3, 4 | Unit tests; detour cap holds; S04 run completes |
| 6 | Frontend dashboard, map | Command Center, Route Planner, Forecast, Incidents, Analytics pages | 6 | 2 (mock data first) | Demo flow works end to end |
| 7 | Real-time integration, side-by-side | WebSocket frames, two synchronised runs (baseline vs TransitIQ) | 3 | 3, 5, 6 | Identical seeds/incidents on both sides |
| 8 | Testing, experiments, performance | Strategies A-E x S01-S12 x 3 seeds, Locust load test, failure-mode tests | 3 | 5, 7 | Results reproducible from one command |
| 9 | Deployment, docs, presentation | Local/Docker run script, docs update, slides, recorded demo, rehearsal | 2 | 8 | Rehearsed twice; offline demo works |

Parallel tracks: Phases 2, 3 and 4 depend only on Phase 1 and can start at the same time; Phase 6 can start on mock JSON that follows [api_specification.md](api_specification.md). Priority order when time runs short: (1) reliable simulation, (2) working network-level optimisation, (3) measurable baseline comparisons, (4) prediction, (5) visualisation, (6) presentation reliability.

Total of about 29 person-hours for Phases 2-9.

## Allocation by team size

* **3 developers.** D1: Phases 2 + 5 (backend, routing, coordinator). D2: Phases 3 + 4 + 8 (simulation, ML, experiments). D3: Phases 6 + 7 + 9 (frontend, integration, presentation). Tight: plan on the MVP fallback.
* **4 developers.** D1: 2 + 5. D2: 3 + 7 (simulation engine, WebSocket, side-by-side). D3: 6 (frontend). D4: 4 + 8 (ML, experiments, load test). Phase 9 is shared.
* **5 developers.** As for 4, plus D5 on testing, failure-mode verification, docs and the presentation (8, 9), which frees D4 for ML only.

## Timeline (Asia/Dhaka)

| Time | Milestone |
|---|---|
| 24 Dec 10:30-15:00 | Phases 2, 3 and 4 in parallel; Phase 6 on mock data |
| 24 Dec 15:00-21:00 | Phase 5; frontend pages on the real API |
| 24 Dec 21:00-02:00 | Phase 7 integration; experiments (Phase 8) start |
| 25 Dec 02:00-08:00 | Experiments complete (rest shifts); failure-mode tests, load test |
| **25 Dec 08:00** | **Feature freeze**: only bug fixes from here on |
| 25 Dec 08:00-10:30 | Phase 9: slides, recorded demo, rehearsal |
| 25 Dec 11:00 | Submission |

## MVP fallback (if fewer than 12 hours remain, or by 24 Dec 21:00 if Phase 5 is not done)

1. Keep: `/api/network`, `/api/traffic`, `/api/routes` (fastest vs cooperative), one ML model (XGBoost 15 min plus a persistence baseline), map with congestion colours, an accident scenario (S04) comparison of strategy B vs D on 3 seeds.
2. Drop: WebSocket (use polling), experiments API (use a CLI script), Pareto analysis, load test, S09-S12.
3. Present the dropped items as designed future work, with the docs as evidence.

## Risk register

| Risk | Likelihood | Mitigation |
|---|---|---|
| Coordinator shows no gain on mild synthetic congestion | Medium | Evaluate S02/S04/S05/S07 with peak demand; report honestly |
| Frontend takes too long | High | MVP page set; prebuilt map layer from `sim_edges.geojson` |
| Model barely beats persistence | Medium | Report it; highlight incident and long-horizon subsets |
| Demo machine failure | Low | Recorded video plus the static results table |

## Dataset issue register (Phase 1.6, Issues 01-13)

Each brief issue has a risk entry. "Residual risk" is the risk that remains for Phase 2 and later after the Phase 1.6 work.

| Issue | Finding | Action taken | Residual risk | Impact on later phases | Mitigation | Evidence |
|---|---|---|---|---|---|---|
| 01 Flow calibration gap | Comparison valid (whole approach, one direction). Simulated comparable approaches carry about 15 % of the observed flow; capacity is not the limit, demand on those approaches is | Matched per-lane and busiest-approach comparisons; no forced agreement | **High** for absolute flows | Flow values cannot be presented as Dhaka flows | Show flows relative to capacity; claim only relative strategy effects | [traffic_flow_audit.md](audits/traffic_flow_audit.md) |
| 02 Weak temporal variation | V2 controlled approaches dominated by the fixed 240 s cycle (hour-within-road variance 2.4 %) | V2.1 time-of-day plans: 18.6 %, night speed about twice the peak | **Medium**: daytime peak and midday remain almost equal | Forecasting gains will be small overall | Report on congested and incident subsets; use same-slot baselines | [temporal_variation_audit.md](audits/temporal_variation_audit.md) |
| 03 Demand reduced by half | Maximum stable demand between 0.50 and 0.55 × V1; 0.60 halves network speed; ≥ 0.70 gridlocks | Kept 0.5; 0.55-0.60 as stress scenarios | Low | Peak and surge scenarios approach saturation quickly | Use the demand table to choose scenario levels | [final_calibration_report.md §4](final_calibration_report.md) |
| 04 Trip accounting | The 877 trips are 738 unserved (no open path during closures) + 138.56 removed by closure; residual 10⁻⁸ | Full reconciliation; regression test | None | - | Test in `tests/test_phase16_datasets.py` | [trip_accounting_reconciliation.md](audits/trip_accounting_reconciliation.md) |
| 05 Feature availability | Queue and utilisation are simulator-only | Operational and simulator feature manifests; leakage report | Low | Operational models will be weaker than simulator-enhanced ones | Train on the operational set; report the simulator set only as an upper bound | [ml/feature_inventory.md](ml/feature_inventory.md) |
| 06 Short junction connectors | 180 connectors, zero storage, positive time, 48 connector-only loops | Excluded from evaluation; kept for connectivity | Low | Routers could exploit loops | Loopless paths; U-turns as movements | [final_data_quality_audit.md §1](audits/final_data_quality_audit.md) |
| 07 Inferred signals | 22 / 51 approaches = 9 / 21 junctions; 18 inferred junctions have no OSM signal within 30 m | Documented; classification unchanged for comparability | **Medium** | E3 results depend on assumed signals and timing | Label inferred signals; sensitivity runs | [final_data_quality_audit.md §2](audits/final_data_quality_audit.md) |
| 08 Timestep sensitivity | 10 s within about 7 % of 5 s; 30 s up to 47 % off | Kept 10 s | Low | - | Do not raise the substep in live mode | [final_calibration_report.md §5](final_calibration_report.md) |
| 09 Travel-time validity | Little's law within 1 % in steady state; +14 % in growing and −6 % in recovering queues against FIFO cohorts | Documented; probe method for ETAs | Medium | Interval travel times overstate ETAs during queue growth | Follow cohorts along paths for ETAs | [final_calibration_report.md §6](final_calibration_report.md) |
| 10 No independent holdout | No independent open Dhaka source found | Leave-one-site-out sensitivity | **High** | Calibration cannot be validated externally | Disclose; seek more sites | [traffic_measurement_verification.md §5](audits/traffic_measurement_verification.md) |
| 11 V2 reproducibility | Full 30-day V2 regeneration: 13 of 14 files byte-identical and equal to the manifest SHA-256; metadata differs only in command, timestamp and runtime | Resolved | None | - | Re-run `compare_regeneration.py` after engine changes | [final_data_quality_audit.md §7](audits/final_data_quality_audit.md) |
| 12 GitHub consistency | HEAD = origin/main = 7b648b4 | New commits on top; no rewrite | None | - | - | [final_data_quality_audit.md §8](audits/final_data_quality_audit.md) |
| 13 Signal-cycle aliasing (new, found during the ML readiness check) | Fixed-time cycles that do not divide 300 s give 5-min speeds a periodic red-time component (persistence error 1.06 at lag 4 against about 2.0 at other lags in the day); phases repeat daily | Documented; baselines compare with target-time slot history; diagnostic in `baseline_metrics.json` | **Medium** | Synthetic short-horizon accuracy is inflated; historical baselines look strong | Report subsets; compare with the slot baseline; optionally randomise daily offsets in a later engine version | [ml_dataset_readiness.md §4](ml/ml_dataset_readiness.md) |
