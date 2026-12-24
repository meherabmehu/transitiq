# TransitIQ: final project completion report (Phases 3 and 4)

Date: 25 December 2026 (Asia/Dhaka). Baseline for comparison: Phase 2B hardening commit `8fa618e` (25 Dec 2026, 00:47 +06:00). All traffic data is **synthetic** (V2.1); road geometry, hospitals and turn rules are real OpenStreetMap data. Every number below was produced by code in this repository; commands and files are named next to it.

---

## A. Executive summary

TransitIQ is now a complete, working product: an eight-page web application on top of the Phase 2 backend, runnable offline from one command or as a Docker image, with a presentation, script, Bangla notes and judge Q&A.

* **Phase 3 (frontend)** added the React application: Command Center, Traffic Forecast, Incidents, Route Planner, Emergency Response, Network Impact Lab, Digital Twin, and Analytics & Research. Every page uses the real API, labels its data as synthetic, simulated, recorded or real, and has a plain-language "How to read this page" panel.
* **Phase 4 (delivery)** added a performance investigation, a one-command start script, a verified Docker image that serves the web app, user, deployment and offline-demo guides, screenshots, the deck (PPTX and PDF), the 10-minute script, Bangla notes, judge Q&A and the submission checklist.
* **Tests at the final commit:** 367 backend and 81 repository tests pass; 15 frontend unit tests pass; lint is clean; the end-to-end suite passes against the final Docker image (section U). At the baseline there were 440 tests and no frontend.
* **Two real bugs** were found by testing the integrated product and fixed with regression tests: the WebSocket rejected the app when the backend served it itself, and the app's catch-all route swallowed routes added in tests.
* **Negative results are kept**: throughput still falls from 16.3 to 8.4 requests/s between 50 and 100 clients on a laptop; coordination (B–F) is not significantly better than fastest-time routing; most fixed diversions make traffic worse.
* **Readiness: CONDITIONAL GO** (section AC): ready to present as a simulation-based decision-support prototype, on the condition that the qualifiers in section AB are stated.

## B. Final architecture

```
datasets/ (OSM network, V2.1 synthetic traffic, scenarios)   models/ (XGBoost, conformal intervals)
        |                                                          |
        v                                                          v
backend/app  FastAPI, one process (uvicorn, 1 worker), SQLite with migrations
  15 services: road network, traffic replay, forecasts, alerts, routing (A–F), incidents,
  emergency (E1–E3), simulation, digital twin, diversion impact, analytics, demand,
  evaluation artifacts, scenarios, realtime (WebSocket /api/v1/ws)
  security: SHA-256 token digests, 3 roles, rate limits, CSP, request timeouts
        |  REST /api/v1/*  +  WebSocket
        v
frontend/dist  React 19 + TypeScript (Vite 7), served by the same backend (SPA catch-all)
  MapLibre 5 map with a bundled offline street layer, TanStack Query, Recharts
```

* Start: `python scripts/start_demo.py` (checks Python, packages, build, datasets and `.env`, then runs uvicorn on port 8900). Docker: `docker build -t transitiq:release .` (Node stage builds the app, Python stage serves it).
* Details: `docs/architecture.md`, `backend/docs/architecture_decisions.md`, `docs/deployment_guide.md`.

## C. Phase status

| Phase | Scope | Status | Evidence |
|---|---|---|---|
| 1 | Data foundation, OSM network, V1 dataset | Complete | `docs/phase_2_readiness.md` |
| 1.5 | Calibration, V2 dataset | Complete | `docs/phase_1_5_completion_report.md` |
| 1.6 | V2.1 dataset, signal cycles, audits | Complete | `docs/phase_1_6_completion_report.md` |
| 2A | Backend services, ML models, routing | Complete | `backend/docs/phase_2a_completion_report.md` |
| 2B | Optimisation, twin, emergency, impact, load test, hardening | Complete with documented gaps | `docs/phase_2b_completion_report.md`, `docs/phase_2b_hardening_completion_report.md` |
| 3 | Frontend, eight pages, tests | Complete | sections D–G, S, U, V |
| 4 | Performance investigation, deployment, docs, presentation | Complete; P2 items deferred | sections P, W, X, Z |

## D. Frontend design system

Defined once in `frontend/src/styles/index.css` (Tailwind 4 theme tokens) and the shared components in `frontend/src/components/`.

* **Palette** (calm, map-first; colour carries meaning only): canvas `#f4f3ef`, surface `#ffffff`, ink `#1a2126` / `#46515b` / `#6b7680`, accent (petrol) `#0e5e6f`, route blue `#1f5fd6`. Status colours are reserved: good `#2e7d32`, caution `#b7790a`, bad `#c62828`, severe `#6a1b9a`, unknown `#8c9196`. Congestion always comes with a text label or legend, never colour alone; missing readings are drawn dashed grey.
* **Type:** system UI font stack (Segoe UI Variable first), monospace only for identifiers; tabular figures for numbers.
* **Shape:** radii 4/6/8 px, one pop-over shadow, no gradients or decorative stripes.
* **Shared components:** page header with provenance tags (`Synthetic data`, `Simulation`, `Recorded experiment`, `Forecast`, `Real map data (OSM)`), stat tiles, notices (info/warning/error with retry), "How to read this page" dialog, role gate (`RequireRole`), map with layer switcher and legend, table views for every chart.
* Rules for contributors are in `frontend/README.md`.

## E. Non-technical UX

* Each page opens with a one-sentence answer ("64 road segments are heavily congested…") before any chart.
* Plain words instead of jargon: "total travel time" with "veh·h" explained in the help panel; "likely range" for prediction intervals; "Today's routing" for the canonical baseline.
* Every number that is synthetic or simulated carries a tag; recorded experiments say how many seeds.
* Operator actions are shown to visitors as sign-in prompts, not as disabled buttons without explanation.
* Errors say what happened and offer Retry; the app recovers by itself when the server comes back.
* Accessibility: skip link, landmarks, labelled controls, keyboard-reachable map controls, visible focus, table alternatives for charts, colour plus text for status. Responsive from phone (Pixel 7) to desktop; on phones navigation moves into a drawer and the header compacts.
* User guide: `docs/user_guide.md`.

## F. The eight pages

| Page | Route | What it answers | Main API calls |
|---|---|---|---|
| Command Center | `/` | How is the network now, what needs attention | `/traffic/summary`, `/traffic`, `/alerts`, `/incidents`, `/analytics/network-health` |
| Traffic Forecast | `/forecast` | Where will congestion be in 5/15/30 min, how reliable | `/predictions`, `/alerts`, `/traffic`, ML evaluation artifacts |
| Incidents | `/incidents` | Active incidents; report and clear (operator) | `/incidents` (GET/POST/PATCH) |
| Route Planner | `/routes` | Best legal route for a trip, with range and warnings | `/routes`, `/routes/compare`, ETA evaluation artifact |
| Emergency Response | `/emergency` | Nearest reachable hospitals by road time; E1–E3 comparison | `/emergency/facilities`, `/emergency/requests`, `/emergency/dataset`, recorded emergency results |
| Network Impact Lab | `/impact` | What a diversion does to the whole network | `/impact/pairs`, `/impact/diversions` (operator), stored study CSV |
| Digital Twin | `/twin` | Today's routing vs TransitIQ under identical conditions | `/twin/comparisons` (+ frames, timeseries), `/twin/scenarios/capabilities`, `/evaluation/results` |
| Analytics & Research | `/research` | Q1–Q5 evidence, strategy comparison, scalability, limits | `/evaluation/compare`, `/evaluation/artifacts/*`, `/demand/profile`, `/analytics/bottlenecks`, `/forecast` |

All pages share `/network` (map geometry), `/system/session` (sign-in) and the WebSocket.

Screenshots of each: `docs/screenshots/desktop/01`–`08`.

## G. API integration coverage

* The backend exposes 78 paths (`docs/frontend_integration/openapi.json`, regenerated from the running server in this phase; it now includes `/api/v1/system/session`).
* The frontend calls **41 of the 78 paths** (each OpenAPI path matched against the API paths in `frontend/src`), covering every service: system, traffic, replay, forecasts, predictions, alerts, network, facilities, zones, routes, incidents, emergency, simulation status, twin, impact, analytics, demand, scenarios and evaluation artifacts, plus the WebSocket for live updates.
* The 37 paths not called by the UI: health probes (3), system metrics, audit log and test events, manual simulation control (`/simulation/start`, `step`, `pause`, … , runs), route assignment, validation, alternatives and reroute, optimisation plans, the experiments listing, the emergency probe endpoint of the twin, and extra demand and analytics views (OD matrix, events, corridors, directional, utilisation, incident impact, congestion, CSV export). They are tested in the backend suite and documented at `/api/v1/docs`.
* The typed client is `frontend/src/api/client.ts` (bearer token from the session, structured error type, abort and timeout handling); unit-tested in `client.test.ts`.

## H. Backend functionality

Unchanged in scope from Phase 2B, with these Phase 3/4 changes:

| Change | Commit | Test |
|---|---|---|
| `/api/v1/system/session` (role of the current token, never echoes it) | `c0eb67a` | `test_security.py::test_session_reports_role_without_echoing_token` |
| Static web-app serving with SPA catch-all and CSP | `c0eb67a` | `test_frontend_mount.py` (SPA fallback, assets, separate CSP) |
| Hardening and engineering result files served as artifacts (CSV as JSON rows) | `5e32031` | `test_analytics_extended.py` (artifact coverage, path confinement) |
| Incident-effects LRU cache (256 entries keyed by version and minute) | `3dd52cc` | `test_effects_cache_keeps_several_intervals` |
| WebSocket allows same-origin pages without listing them | `8c39f8a` | `test_same_origin_page_is_allowed_without_listing_it` |
| Test settings disable web-app serving (hermetic tests) | `e6e3497` | full suite |

## I. Prediction and uncertainty

Unchanged models (`models/prediction/pred-v2.1-2026.12.24/`). Test MAE on held-out synthetic days (`docs/ml/prediction_model_report.md`):

| Horizon | XGBoost | Same-slot history | Hourly profile | Persistence | 90 % interval coverage |
|---|---|---|---|---|---|
| 5 min | 0.793 | 0.86 | – | 1.82 | 0.904 |
| 15 min | 0.811 | 0.86 | 1.25 | 1.67 | 0.904 |
| 30 min | 0.821 | 0.86 | – | 1.78 | 0.907 |

Under signal-timing jitter the 15-min MAE rises to 1.386 and coverage falls to 0.743 (`docs/ml/issue13_robustness_report.md`). The congestion-onset classifier reaches onset F1 0.661 (persistence 0.063); the headline F1 0.993 is inflated and no longer quoted. The Traffic Forecast page shows the range, the reliability label and the degraded flag for every road.

## J. Routing and ETA

Turn-aware edge-based routing with closures and 25 turn restrictions; served ETA bias −0.2 % overall (−2.9 % while queues grow, +2.5 % while they clear) after the Phase 2B cohort correction (`docs/routing_engine_report.md`). The Route Planner shows up to three legal routes, each with time range, "+x % vs fastest", worst congestion and "Respects turn rules and closures". An incident reported on the Incidents page changes the recommended route on "Recheck with latest traffic" (verified in the browser).

## K. Optimisation and fairness

Morning peak S02, all drivers following, change in total travel time vs today's routing (`/evaluation/compare`, 3–5 seeds): A +683, B −234, C −289, E −287, F −287 veh·h (today 4,504 veh·h). B–F overlap within their 95 % intervals; coordination (H1) remains a documented negative result. The fairness cap (15 %) and congestion weight move total travel time by at most 3.6 veh·h; about 1.8 % of drivers see a longer realised detour than predicted. Shown on the Analytics & Research page with confidence whiskers and a table view.

## L. Digital twin and scenario coverage

Paired comparisons (same snapshot, demand draws, incidents, signals and seed) are run from the Digital Twin page and persisted to `backend/var/runs/comparisons`, reloaded at startup. Example verified in this phase: S10 demand surge, F at 50 % adoption, seed 42: −336 veh·h (−3.9 %), longest queue +14 vehicles; the page shows the worse row and the playback. Scenario coverage: F beat today's routing in all 10 additional scenarios (one seed each), −0.7 % to −4.9 %; on S03 evening peak it was +3.2 veh·h worse than fastest-now routing (`docs/scenario_capability_matrix.md`).

## M. Emergency

Hospital ranking is an exact one-to-many network search, tested equal to brute force. In the recorded experiment (`experiments/phase2b/results/emergency_results.csv`, 60 requests, one seed), over the 42 requests reachable by all three methods, simulated signal priority (E3) cut the median trip by 55.5 s vs emergency-aware routing (E2), never slower, at +65.3 veh·h in total for other traffic. Reachability of the 2,000 synthetic request origins: 1,463 reachable, 151 with a detour, 386 unreachable on the simulated network. **Consistency fix in this phase:** the Emergency page and `docs/requirements_traceability.md` summed the cost over all 60 requests (65.37, shown as +65.4) while the median saving was taken over the 42 requests reached by all methods. Recomputed from the CSV, both figures now use the same 42 requests (+65.3), as in the Phase 2B reports; the page (`frontend/src/pages/emergency/RecordedEvidence.tsx`), the matrix and the deck say so. The page rounds the median to 56 s.

## N. Diversion and network impact

Recorded study: 70 diversion pairs, 22 improve total travel time; the median worsens with the diverted share from +10 veh·h at 10 % to +329 at 100 %. Ten-road policy study (one seed): fixed 20 % 3 better / 0 same / 7 worse; adaptive assess-before-divert 4 / 6 / 0; the queue-term variant 3 / 4 / 3 (`experiments/phase2b/hardening/results/diversion_study_summary.csv`, columns `n_improved`, `n_unchanged`, `n_worse` added in `cc4c4f2`). The Network Impact Lab shows the study, runs live what-ifs for operators (verified: road `9993222692_6904724173_0`, 20 %, 08:00, 60 min: −144 veh·h, 10 slower roads) and ends on the policy table.

## O. Research questions

| Question | Answer (simulation, synthetic) | Page |
|---|---|---|
| Q1 Can individually shortest routes worsen the network? | Yes: +5.9 % TSTT at 50 % adoption (0 of 5 seeds better), +15 % at 100 % | Analytics & Research |
| Q2 Does predictive coordinated routing beat current behaviour? | Yes vs today's routing in S02 and all 10 extra scenarios; not significantly vs fastest-time routing; worst case S03 +3 veh·h vs B | same |
| Q3 What happens when many take the same alternative? | Fixed diversions mostly worsen TSTT; assessing first was never worse | Network Impact Lab |
| Q4 How does benefit depend on adoption? | Most of the gain by 50 %; flattens above 75 % | Analytics & Research |
| Q5 What is prediction worth? | About +55 veh·h when accurate; −39 veh·h with large errors | same |

Full answers: `docs/research/research_questions_q1_q5.md`.

## P. Remaining Phase 2B gap-closure results

Status of every Phase 2B weakness (W1–W19 in `docs/phase_2b_hardening_completion_report.md`) after Phases 3 and 4. "Phase 3/4 change" lists only what changed since `8fa618e`.

| ID | Weakness | Phase 2B status | Phase 3/4 change | Final classification |
|---|---|---|---|---|
| W1 | Flow ≈ 15 % of DhaTraX | Documented | Stated on slides 4 and 12, on the Research page and in the guides | Documented but unresolved |
| W2 | Weak daytime peak | Documented | none | Documented but unresolved |
| W3 | Demand thresholds | Stress-tested | none | Documented but unresolved (stress-tested) |
| W4 | ETA bias | Improved | none | Improved with evidence |
| W5 | Signal timings assumed | Documented | none | Documented but unresolved |
| W6 | No independent holdout | Documented | none | Documented but unresolved |
| W7 | 6 illegal generator routes | Mitigated | none | Mitigated |
| W8 | 16 unresolved turn relations | Resolved | none | Resolved with evidence |
| W9 | Emergency reachability | Documented | Unreachable origins shown in the Emergency page; figures corrected in docs (section M) | Documented but unresolved |
| W10 | Signal-cycle aliasing | Mitigated | Degraded and reliability flags visible on the Forecast page | Mitigated |
| W11 | Interval undercoverage on incidents | Improved (not served) | none | Improved with evidence (not served) |
| W12 | Inflated onset F1 | Resolved | Delivery material quotes onset F1 0.661 only | Resolved with evidence |
| W13 | Coordination benefit unproven | Negative result | Shown with confidence intervals in the app and deck | Documented but unresolved (negative result) |
| W14 | Diversions mostly worsen TSTT | Mitigated | Adaptive policy result is the closing table of the Impact Lab | Mitigated |
| W15 | Twin not reachable over API | Resolved | Digital Twin page uses it end to end | Resolved with evidence |
| W16 | Twin completion race | Resolved | none | Resolved with evidence |
| W17 | Scenario coverage | Improved (one seed) | Coverage table on the Research page | Improved with evidence (one seed) |
| W18 | VDF sensitivity | Deferred | Not run (P2, time) | Deferred with justification |
| W19 | Production-scale performance | Documented | Investigated: CPU profile and contention measurements; LRU cache kept; process pool tried and reverted; load test not re-run | Documented but unresolved |

P2 items from the master prompt: **mixed-data ML retraining** and **VDF sensitivity** were not run, and **additional seeds** were not added. Justification: the integrated product, its tests and the delivery material had priority before the freeze; each run needs hours of simulation on the same laptop. All three remain listed in section AB.

## Q. Dataset integrity

No dataset was modified in Phases 3 and 4. The three large V2.1 tables are verified at startup against `datasets/manifests/complete_dataset_manifest.json` (SHA-256) and are mounted read-only in Docker. Integrity guards: `tests/test_canonical_integrity.py`, `backend/tests/test_ml_guard.py`, `ml/guard.py`. The repository tests (81) pass at the final commit.

## R. Security and reliability

* Tokens are configured only as SHA-256 digests; constant-time comparison; fail closed without configuration; roles `traffic_operator`, `emergency_operator`, `admin`. The web app keeps the token in the tab session only. The WebSocket authenticates by first message, never by URL.
* Rate limits on HTTP and WebSocket; request timeouts (504) and safe 500 bodies (tests); CSP on served pages.
* Demo tokens are generated into `backend/var/demo_tokens.txt` (ignored by Git) and never printed in documents. A throwaway token was used for the Docker smoke test and deleted afterwards.
* Reliability: twin comparisons persist across restarts; the app shows "Server unreachable" with Retry and recovers on its own; what-ifs are in memory only (documented).
* Known gaps: tokens do not expire; single process; SQLite.
* Details: `backend/docs/security_reliability_report.md`.

## S. Frontend test results

Commands from `frontend/`:

| Check | Command | Result |
|---|---|---|
| Type check and build | `npm run build` | passes (`tsc -b` strict, Vite build; MapLibre chunk 1.06 MB) |
| Lint | `npm run lint` | clean (ESLint 9, typescript-eslint, react-hooks) |
| Unit tests | `npx vitest run` | 15 passed (format 7, API client 5, UI components 3) |

All three were re-run after the last frontend change (Emergency page): build, lint and 15 unit tests pass.

## T. Backend test results

| Suite | Command | Baseline `8fa618e` | Final |
|---|---|---|---|
| Backend | `cd backend && ../.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` | 359 passed | **367 passed** in 303.6 s, exit 0 |
| Repository (datasets, models, integrity) | `.venv/Scripts/python.exe -m pytest tests -q -p no:cacheprovider` | 81 passed | **81 passed** in 25.5 s, exit 0 |

During Phase 4, three backend tests failed once (`test_unhandled_exception_returns_safe_500`, `test_request_timeout_returns_504`, `test_metrics_record_real_requests`) because the app's catch-all route, active once `frontend/dist` exists, answered the routes these tests add after app creation. Fix: tests run with web-app serving off (`e6e3497`); the full suite then passed (367).

## U. End-to-end results

Playwright (`frontend/e2e/pages.spec.ts`, Microsoft Edge), two projects: desktop 1440×900 and Pixel 7. Tests: each of the eight pages loads with a heading and a provenance tag, no "Server unreachable" and no console errors (map tiles excepted); operator actions show sign-in prompts to visitors; the skip link works (desktop only); the help dialog explains the page.

| Target | Result |
|---|---|
| Vite dev server, earlier in Phase 3 | desktop all passed; mobile 10 passed, 1 skipped |
| Production build served by the backend (port 8900), after the WebSocket fix | 21 passed, 1 skipped |
| Docker image `29612ccc1003` (code of `3fd323c`, port 8910), first run | 20 passed, 1 failed, 1 skipped: the mobile sign-in test matched the header's hidden desktop label after the header was compacted (`e108f8f`). Test scoped to the main content |
| Same image, rerun after the test fix | 21 passed, 1 skipped |
| **Final image `9d53b8d4a5af`** (final code, including the Emergency page fix) | **21 passed, 1 skipped** (1.3 min) |

The skipped test is the skip-link check on mobile, where it does not apply.

## V. Visual QA and screenshots

`docs/screenshots/` (taken from the production build with real API data):

* desktop (1440×900): 01 Command Center, 02 Traffic Forecast, 03 Incidents, 04 Route Planner, 04b route result, 05 Emergency, 05b hospital ranking, 06 Network Impact Lab, 07 Digital Twin, 07b help panel, 08 Analytics & Research, 08b scalability section;
* tablet: 01–04; phone: navigation drawer, 01, 02, 06, 08.

Visual QA found and fixed: the Emergency page computed the benefit and the cost over different sets of requests (section M); the phone header overflowed (replay pill, alert badge and sign-in button now compact, `e108f8f`); "−0" printed for zero changes (`fmtSigned`); two incorrect research sentences on the Research page (Q1 and Q2 wording). Deck visual QA (section Z) fixed a truncated chart axis, overlaps and wrapping titles.

## W. Performance

`backend/docs/performance_investigation.md` (Phase 4) and `docs/phase2b_performance_report.md` (Phase 2B load test, not re-run):

* Load test, laptop, single process: 16.3 req/s at 50 clients; 8.4 req/s at 100 clients, p95 16.5 s.
* Steady state single thread 15–21 req/s; CPU about 60 % route search, 12 % traffic state, 2 % incidents.
* While an impact simulation runs in the same process, a mixed workload drops from 16.7 to 3.4 req/s; with the simulation in a separate process, 2.0 req/s; two pure-Python busy loops alone give 1.9 req/s. Conclusion: on this 4-core laptop, most of the high-concurrency drop is machine-level contention, so the load test's 100-client figure mostly measures the laptop.
* Changes kept: incident-effects LRU cache. Tried and reverted: a process pool for impact simulations (no gain on this machine).
* **Not demonstrated:** capacity at scale. Classification: documented but unresolved (W19).

## X. Deployment and offline demo

* **Local:** `python scripts/start_demo.py --check` then `python scripts/start_demo.py`; ready in about 10–20 s on port 8900. Verified repeatedly during Phase 4; the server used for screenshots and the deck was started this way.
* **Docker, final verification (25 Dec 2026, image `sha256:9d53b8d4a5af`, 2.13 GB, Docker 29.8.0, built from the application code of `ac35e15`, unchanged through `dac8844`):** healthy about 15 s after start; runs as non-root user `transitiq`; `/api/v1/health/ready` ready (database ok, migrations 0002 up to date); 15 of 15 services `available`; `/`, `/twin` and `/emergency` return the web app; `/api/v1/system/session` with a throwaway admin token returned role `admin`; an unauthenticated POST returned 401; stored hardening results served (200); full end-to-end suite 21 passed, 1 skipped. The container, its volume and the throwaway token were removed afterwards. An intermediate image of `3fd323c` (`29612ccc1003`) passed the same checks.
* **Offline:** everything except the optional OSM background tiles works without internet (bundled street layer). Guide: `docs/offline_demo_guide.md` (preparation, demo path, backup flow, recovery table, claims to qualify).
* **No public deployment** was made.

## Y. Competition requirements and F01–F24

`docs/requirements_traceability.md` maps C1–C8, the technical expectations, Q1–Q5, the ten evaluation requirements and F01–F24 to code, pages, endpoints, evidence and limits. Summary:

* C1–C8: all addressed; C-level claims about real-world performance are qualified as simulation on synthetic data.
* F01–F24: implemented and shown in the app, except F19 emergency signal priority (experimental, simulation only) and the deferred extensions listed as such (mixed vehicle types, emissions, public transport).
* Implemented vs simulated vs deferred, final table: `docs/competition_compliance.md`, section 5. AI-assistance disclosure: section 4 of the same file.

## Z. Presentation and submission artifacts

Kept outside the repository in the separate `documentation` folder (presentation, guide and speaking notes):

| File | Content |
|---|---|
| `TransitIQ_presentation.pptx` | 13 slides, editable (theme, layouts, sections, speaker notes). Charts are native and their values were read from the running API and the recorded result files when the deck was built; screenshots are from `docs/screenshots/` |
| `TransitIQ_presentation.pdf` | PDF export from PowerPoint |
| `presentation_script.md` | 10-minute script with timing, exact demo steps, metrics table, backup flow, claims to qualify |
| `bangla_prep_notes.md` | Team preparation in Bangla |
| `judge_qa.md` | 25 questions with short answers and evidence |
| `submission_checklist.md` | The 21 deliverables, pre-freeze steps, hygiene checks |

Deck checks: opened and exported by PowerPoint 16 without a repair prompt; every slide image inspected; fixed a bar chart whose axis started at 3,000 (now change vs today from zero), overlapping screenshots, wrapping titles and a duplicated screenshot. Two figures were corrected against the source files while building it (emergency +65.3 over 42 requests; interval coverage under jitter added to the forecast slide).

## AA. Git commits and final repository verification

Commits since the Phase 2B baseline `8fa618e` (all authored by the team account, no co-author or tool attribution):

| Commit | Change |
|---|---|
| `c0eb67a` | frontend foundation, Command Center, session endpoint, static web-app serving |
| `5e32031` | Digital Twin page; hardening and engineering artifacts served |
| `cc4c4f2` | unchanged and worse outcomes counted in the diversion study summary |
| `c7ca3ac` | Route Planner, Emergency Response, Traffic Forecast and Incidents pages |
| `3d4bc2e` | Network Impact Lab and Analytics & Research pages |
| `abf90c5` | frontend lint, unit and end-to-end tests; frontend built into the Docker image |
| `3dd52cc` | incident-effects cache; performance investigation |
| `8c39f8a` | same-origin WebSocket; one-command demo start script |
| `e108f8f` | compact phone header; screenshots of all pages |
| `e6e3497` | hermetic backend tests when a frontend build exists |
| `3fd323c` | user, deployment and offline-demo guides; traceability update |
| `ac35e15` | Emergency page: benefit and cost over the same 42 requests; corrected screenshot and traceability |
| `d2feec4` | sign-in prompt e2e check scoped to the page content |
| `ca6f5b7` | OpenAPI contract refreshed from the running server; planning spec marked superseded |
| `dac8844` | delivery package: deck (PPTX, PDF), script, Bangla notes, judge Q&A, submission checklist |
| (next) | this report and the final Docker verification record in `docs/deployment_guide.md` |

Final verification: after pushing `dac8844`, `git fetch origin` and `git rev-parse HEAD origin/main` both returned `dac88448d477e5812c99881b0fd9d7890d3a778d`. The commit that adds this report is pushed and checked the same way; its hash is given in the delivery message, since a file cannot contain the hash of its own commit.

Repository hygiene (checked with `git ls-files`): no `.env`, `backend/var/`, virtual environments, `node_modules`, caches, build output or test reports tracked; the three large V2.1 tables are not in Git; no commit message contains co-author or tool attribution.

## AB. Remaining limitations

1. All traffic is synthetic; no independent real-world holdout; simulated flow is about 15 % of DhaTraX counts; weak daytime peak.
2. Forecast accuracy and interval coverage are optimistic: under varied signal timing MAE rises to 1.39 km/h and coverage to 0.74.
3. 3–5 seeds per strategy; the diversion study and scenario coverage used one seed; B–F are not significantly different.
4. Aggregate fluid queue model, stable only up to about 0.55 × V1 demand; assumed signal timings.
5. Emergency signal priority is simulated; no real signal control.
6. Capacity at scale not demonstrated (single process, SQLite, laptop); tokens do not expire; what-ifs are kept in memory only.
7. Not run: mixed-data ML retraining, VDF sensitivity, extra seeds. Deferred extensions: mixed vehicle types, emissions, public transport.
8. No public deployment.

## AC. Readiness recommendation

**CONDITIONAL GO.**

The product is complete, integrated, tested at the final commit, runnable offline and in Docker, and the delivery package is ready. The conditions are about how it is presented, not about missing work:

1. Present it as a simulation-based decision-support prototype on synthetic traffic; state the qualifiers in the presentation script (`documentation/presentation_notes/presentation_script.md`, kept outside the repository) ("Claims that need qualification").
2. Pre-run the Digital Twin comparisons and the Impact Lab what-if before the talk, and run the demo on a laptop with no other heavy processes (section W).
3. Keep the PDF and screenshots as the backup.

What would make it an unconditional GO: validation on real traffic data, multi-seed diversion and scenario studies, and a demonstrated multi-process deployment.
