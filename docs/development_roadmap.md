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
