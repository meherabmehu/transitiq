# Frontend integration guide (Phase 2B backend)

For the engineers building the eight TransitIQ pages. It maps every page and feature (F01–F24)
to the backend endpoints, and states the contracts the UI must respect: authentication, the
WebSocket protocol, error envelopes, GeoJSON shapes and the provenance labels that every
number must carry.

* **OpenAPI 3.1:** [`openapi.json`](openapi.json) (generated from the running code by
  `backend/scripts/export_contracts.py`). Interactive docs: `http://127.0.0.1:8900/api/v1/docs`.
* **Real example responses:** [`examples/`](examples/) — one JSON file per call, recorded from
  the running application against the V2.1 dataset (lists trimmed to three items). Nothing in
  them is hand-written; [`examples/_index.json`](examples/_index.json) lists them with their status codes.
* Page specifications: [`../frontend_product_plan.md`](../frontend_product_plan.md).
  Feature/dataset matrix: [`../feature_dataset_matrix.md`](../feature_dataset_matrix.md).

## 1. Running the backend for frontend work

```bash
# repository root, once
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt -r backend/requirements-dev.txt
python scripts/prepare_data.py --version v2.1 --seed 42      # rebuilds the local-only parquet files

# backend/
cp .env.example .env                                         # then set TRANSITIQ_AUTH_TOKENS (digests only)
../.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --port 8900
```

* Create a token digest: `python -c "import hashlib,secrets;t=secrets.token_urlsafe(32);print(t);print(hashlib.sha256(t.encode()).hexdigest())"`.
  Put the digest in `TRANSITIQ_AUTH_TOKENS='[{"name":"dev-admin","role":"admin","sha256":"<digest>"}]'`; keep the token in the frontend's local `.env` only.
* CORS: add the dev origin to `TRANSITIQ_CORS_ORIGINS` (default allows `http://localhost:5173`).
* Start-up takes 2–4 s; the digital twin builds its network on first use (25 s idle, up to ~110 s on a busy machine) — show a progress state.
* One uvicorn worker only (in-process ledger, event bus, rate limiter).

## 2. Rules every page must follow

1. **Synthetic badge.** Every response derived from V2.1 carries `synthetic: true` (and usually
   `dataset_version`, `time_basis`, `data_source`). Show a visible "synthetic" badge wherever such
   numbers appear. Never present them as Dhaka measurements.
2. **Two clocks.** `time_basis` is `"replay"` (replayed synthetic history, `GET /traffic/replay`),
   `"simulation"` (digital twin) or `"wall_clock"`. Never mix them on one axis. All times are
   ISO 8601 with `+06:00` (Asia/Dhaka).
3. **Unknown is not free-flow.** `congestion_level = -1` / `quality = "missing" | "stale"` must be
   drawn grey (Unknown), never interpolated without a label.
4. **Simulation results are simulations.** Impact, twin, emergency E3 and evaluation numbers carry
   `result_type: "simulation"` (or `status: "estimate"` for E3). Label them so.
5. **No placeholder numbers.** If an endpoint returns 501 / 503, show the empty or failure state of
   the page specification, not invented values.

## 3. Authentication and roles

* HTTP: `Authorization: Bearer <token>`. Public endpoints need no token.
* Roles: `traffic_operator`, `emergency_operator`, `admin` (admin satisfies every role).
  | Role needed | Endpoints |
  |---|---|
  | public | all `GET` reads of network, traffic, predictions, alerts, demand, analytics, evaluation, scenarios, simulation status, incidents; `POST /routes`, `/routes/alternatives`, `/routes/compare`, `/routes/validate`, `/routes/reroute`; `GET /impact/pairs` |
  | traffic_operator | `POST /optimization/plans`, `/impact/diversions*`, `POST/PATCH/DELETE /incidents` |
  | emergency_operator | `POST /emergency/requests`, `GET /emergency/requests/{id}` |
  | any operator | `POST /alerts/{id}/acknowledge`, `GET /simulation/state`, `/simulation/runs*`, `GET /system/metrics` |
  | admin | `POST /simulation/{init,start,pause,resume,step,reset,stop}`, `POST /traffic/replay`, `GET /system/audit-log`, `POST /system/test-events` |
* Missing token → 401 `UNAUTHORIZED`; wrong role → 403 `FORBIDDEN`; server without configured
  tokens → 401 `AUTH_NOT_CONFIGURED` (fails closed).

## 4. Errors

Every error uses one envelope:

```json
{"error": {"code": "UNKNOWN_ROAD", "message": "Road '1_2_0' is not in the simulation network.",
           "details": {"road_id": "1_2_0"}, "request_id": "82daae74a4b3..."}}
```

Show `message`; branch on `code`; log `request_id` (also in the `X-Request-ID` response header).

| Status | Codes the UI should handle |
|---|---|
| 400 / 422 | `VALIDATION_ERROR` (`details.errors[]` has field locations), `BAD_REQUEST`, `OUT_OF_COVERAGE` (point > 400 m from a routable road, or outside the study area), `OUT_OF_RANGE`, `INVALID_START`, `SCENARIO_INVALID`, `UNKNOWN_STRATEGY` |
| 401 / 403 | `UNAUTHORIZED`, `AUTH_NOT_CONFIGURED`, `FORBIDDEN` |
| 404 | `NOT_FOUND`, `UNKNOWN_ROAD`, `UNKNOWN_ALERT`, `IMPACT_JOB_NOT_FOUND` |
| 409 | `CONFLICT` (e.g. simulation action not allowed in its current state; `details.allowed` lists valid states) |
| 413 / 415 | `PAYLOAD_TOO_LARGE`, `UNSUPPORTED_MEDIA_TYPE` |
| 429 | `RATE_LIMITED`, `IMPACT_QUEUE_FULL` — honour `Retry-After` |
| 501 | `NOT_IMPLEMENTED` (a domain without data on this server) |
| 503 | `DATASET_UNAVAILABLE` (local-only parquet missing; `details.hint` says how to rebuild), `PREDICTION_UNAVAILABLE`, `RESULTS_UNAVAILABLE`, `SERVICE_UNAVAILABLE` |
| 504 | `TIMEOUT` |

## 5. Map contracts (GeoJSON)

* `GET /network?scope=sim` — FeatureCollection of the **517 simulated road segments**; feature `id`
  = `road_id` (`"<u>_<v>_<key>"` OSM ids); properties include `sim_edge_index` (0–516, the order of
  every per-road array), `name`, `highway`, `length_m`, `lanes`, `oneway`, `control_type`,
  `is_junction_connector`, `criticality`. `scope=full` returns the full OSM study network (display only).
* `GET /network/zones` (Point features, demand zones Z01…), `/network/signals`, `/network/facilities?accessible_only=true`
  (hospitals; only the 90 accessible ones are used for emergency routing), `/network/restrictions`.
* Route geometry: `RouteOption.geometry` is a GeoJSON LineString in WGS84 (`[lon, lat]`).
* Study area bounding box: lon 90.33–90.46, lat 23.70–23.83. Clicks are snapped to the nearest
  routable road within 400 m (`RouteResponse.snapping` reports the snapped point and distance).

### Congestion colours (from `GET /traffic/summary` → `congestion_legend`)

| level | label | colour |
|---|---|---|
| -1 | unknown | `#9e9e9e` |
| 0 | free | `#2e7d32` |
| 1 | light | `#9ccc65` |
| 2 | moderate | `#fbc02d` |
| 3 | heavy/severe | `#d32f2f` |
| 4 | standstill | `#6a1b9a` |

Alerts use `level` ∈ `normal | watch | warning | critical | closed` (see `CongestionAlert`); closed roads are
also `closed: true` in traffic frames.

## 6. WebSocket

Endpoint: `ws://<host>/api/v1/ws`. Every server message is an envelope
`{event_id, type, channel, emitted_at, payload, test}`.

```text
client                                   server
  ── connect ─────────────────────────────▶  connection.ack   (anonymous, public role)
  ── {"type":"auth","token":"…"} ────────▶  auth.ack         (optional; first message, within 5 s)
  ── {"type":"subscribe","channels":["traffic","alerts"]} ─▶ subscription.ack
                                         ◀── traffic.updated / alerts.updated / … events
  ── {"type":"ping"} ────────────────────▶  pong              (heartbeat events also arrive)
```

* Never put the token in the URL (query tokens are ignored).
* A forbidden subscription returns an `error` event and the connection stays open.

| Channel | Who | Events |
|---|---|---|
| `traffic` | public | `traffic.updated` — once per replay interval: `interval`, `timestamp`, `summary`, arrays `speed_kph` (null = missing), `congestion_level`, `closed` in `sim_edge_index` order |
| `alerts` | public | `alerts.updated` — active alert list plus `added` / `removed` ids |
| `network_health` | public | `network_health.updated` — observed / missing / stale counts, closed edges, live incidents |
| `closures` | public | `closure.updated` — road id, closed flag, times (no operator names) |
| `routes` | public | reserved (route pushes are REST-only in Phase 2B) |
| `incidents` | operators | `incident.created`, `incident.updated`, `incident.cleared` |
| `simulation` | operators | `simulation.initialized`, `simulation.frame` (< 20 KB; per-road speed/flow/queue + KPIs), `simulation.completed`, `simulation.failed` |
| `emergency` | emergency operator | reserved |

Close codes: 4401 invalid/expired auth, 4403 forbidden channel path, 4408 auth or idle timeout,
1008 protocol violation or message-rate limit, 1012 server restart, 1013 too many connections or
slow consumer. Reconnect with backoff and **re-fetch REST state**: delivery is best effort and REST
is the source of truth.

## 7. Pages → features → endpoints

### Page 1 — Traffic Command Center (F01, F02, F16, F21)
* Map: `GET /network?scope=sim` once; colour from `GET /traffic` (initial) then `traffic.updated`.
* KPIs: `GET /traffic/summary`, `GET /analytics/network-health`; replay clock `GET /traffic/replay`
  (admin can move it with `POST /traffic/replay`).
* Edge click: `GET /network/roads/{road_id}`, `GET /traffic/roads/{road_id}/history?hours=6`.
* Layers: alerts (`GET /alerts`), incidents (`GET /incidents?status=active`), hospitals (`/network/facilities`).
* Sensor failures (F16): grey edges where `quality != "ok"`; `observation_age_intervals` gives staleness.

### Page 2 — Intelligent Route Planner (F04, F05, F13, F17)
* `POST /routes` `{origin, destination, strategy?: "A".."F", alternatives?, mode?, departure_time?, session_id?, fairness_epsilon?}`
  → `RouteResponse`: `routes[]` each with `road_ids`, `geometry`, `distance_m`, `eta_s`, `eta_free_flow_s`,
  `eta_low_s`/`eta_high_s` (bias band), `predicted_detour_pct`, `reliability`, `legal`, `u_turn_nodes`, `explanation`;
  `recommended_index` marks the recommendation;
  plus `strategy`, `assignment_id`, `snapping`, `cost_basis`, `prediction_model`, `limitations`.
* Strategy comparison panel: `POST /routes/compare` (A–F side by side for one trip).
* Diverse alternatives: `POST /routes/alternatives` (detour ≤ 1.6×, overlap ≤ 0.8; some OD pairs
  legitimately have only one route — do not pad).
* Fairness (F13): strategy F keeps every recommended ETA ≤ (1 + ε)·fastest (`fairness_epsilon`, default 0.15).
* Accept / release: `PATCH /routes/assignments/{id}?status=accepted|released`; ledger: `GET /routes/assignments`.
* Rerouting (F04 dynamic): `POST /routes/reroute` with the current route and position; it switches only
  for ≥ 10 % and ≥ 60 s gain, with a 300 s cooldown (the response says why it did or did not switch).
* Check a drawn route: `POST /routes/validate` (turn restrictions, closures, continuity).

### Page 3 — Predictive Traffic Intelligence (F03, F11, F18)
* `GET /predictions?horizon_min=5|15|30&road_ids=…` → `predictions[]` per road: `predicted_speed_kph`, `lower_kph`, `upper_kph`
  (90 % split-conformal interval), `predicted_congestion_level`, `reliability`, `model`. 180 junction
  connectors use a persistence fallback with `reliability: "low"`.
* Alerts (F11): `GET /alerts?min_level=warning`, live via `alerts.updated`; operators acknowledge with
  `POST /alerts/{alert_id}/acknowledge`. `kind` is `current` or `forecast`; `confidence` is a heuristic.
* Model quality panel (F18): `GET /evaluation/artifacts/ml/prediction_results.json` (test MAE per
  horizon next to persistence, same-slot and road-average baselines) and
  `GET /evaluation/artifacts/ml/robustness_results.json` (Issue 13: accuracy drops under signal jitter).

### Page 4 — Network Impact Lab (F06, F07)
* What-if: `POST /impact/diversions` `{source_road_id, diversion_pct, start?, duration_min?, seed?}` →
  **202** job `{job_id, status, poll}`; poll `GET /impact/diversions/{job_id}` every 3–5 s until
  `completed` or `failed` (a cold run takes 1–3 min). Result: `delta_TSTT_veh_h`, measurement and
  recovery parts, `source_delta_tt_s`, `alternative_delta_tt_s_mean`, `secondary_congestion_edges`,
  `top_delta_tt_edges[]` (`road_id`, `delta_tt_s`) for the heatmap, `recovery_minutes_1pct|5pct`.
  Positive `delta_TSTT_veh_h` means the diversion made the network **worse** — show it.
* Precomputed matched pairs: `GET /impact/pairs` (instant; use for the default view).
* Coordinated distribution (F07): `POST /optimization/plans` (operator) → independent vs coordinated
  assignment of a batch of OD pairs with the estimated load per road.

### Page 5 — Digital Twin Simulator (F12, F14, F10, F21)
* Catalog: `GET /scenarios` (S01–S20; `twin_support` says whether the twin runs the full scenario or
  only its demand profile).
* Control (admin): `POST /simulation/init` → wait for `state: "paused"` (`GET /simulation/status`
  or `simulation.initialized`) → `start` / `pause` / `resume` / `step {intervals}` / `reset` / `stop`.
  A wrong-state action returns 409 with `details.allowed`.
* Frames: `simulation.frame` on the `simulation` channel; full arrays: `GET /simulation/state`.
* Saved runs: `GET /simulation/runs`, `GET /simulation/runs/{run_id}`; run KPIs also via `GET /analytics?run_id=…`.
* Side-by-side comparison (live, paired): `POST /twin/comparisons` (admin)
  `{scenario_id, seed, baseline_strategy, treatment_strategy, adoption, epsilon, eval_start?, eval_minutes?}`
  → 202 `{comparison_id: "cmp_…", state: "queued"}`. Poll `GET /twin/comparisons/{id}` (operator)
  until `state` is `completed` / `failed` / `cancelled`; KPIs are in `kpis.baseline`, `kpis.treatment`
  and `kpis.delta` (`treatment - baseline`). Charts: `GET /twin/comparisons/{id}/timeseries`.
  Synchronized playback: `GET /twin/comparisons/{id}/frames?from_interval&limit` (both sides and the
  delta per interval). `POST …/rerun` repeats it with the same inputs; `POST …/cancel` stops it.
  Both sides run `lockstep_paired` in one worker (deterministic, not parallel); the queue holds 4
  jobs (429 `QUEUE_FULL`). Per-scenario coverage: `GET /twin/scenarios/capabilities`.
* Emergency probes in the twin: `POST /twin/emergency-probes` (emergency operator)
  `{request_id}` or `{origin_node, destination_node, request_time, vehicle_type}` → a job read
  with the same comparison endpoints (E1 vs E2 on one simulated trajectory).
* Precomputed paired results of the experiment harness: `GET /evaluation/results` (same seeds,
  demand and incidents for both sides).

### Page 6 — Emergency Response (F09, F19)
* `GET /emergency/facilities?lat&lon&limit` — nearest reachable accessible hospitals by network time.
* `POST /emergency/requests` (emergency operator) `{origin, hospital_id?, vehicle_class?, strategies: ["E1","E2","E3"]}`
  → per strategy `status` (`arrived` / `unreachable` / `estimate`), time, distance, route.
  E3 (signal priority) is **simulated**: `status: "estimate"` with `upper_bound_signal_priority`; no
  real signal is controlled. Unreachable requests are reported with the reason — show them.
* Dataset context: `GET /emergency/dataset` (reachable / with detour / unreachable counts).
* Measured E1–E3 comparison: `GET /evaluation/artifacts/experiments/…` (see `GET /evaluation/artifacts`).

### Page 7 — Incident Management (F08, C5)
* List `GET /incidents?status=scheduled|active|cleared` (paginated), one `GET /incidents/{id}`.
* Create (traffic operator) `POST /incidents` either from a template (`template_id: "INC001"`…) or
  `{road_id, type, capacity_multiplier (0 = closure), duration_min, start?, severity?, description?}`;
  update `PATCH /incidents/{id}`; clear `DELETE /incidents/{id}`.
* Effects are immediate: routing excludes closed roads and slows reduced-capacity roads; the
  `closures` and `incidents` channels push the change.
* Recovery monitoring: `GET /traffic/roads/{road_id}/history`, and the twin for a what-if.

### Page 8 — Analytics and Research (F15, F20, C4)
* Demand (F15): `GET /demand?window=hour|day|week`, `/demand/profile`, `/demand/od-matrix`, `/demand/events`.
* Congestion and bottlenecks: `GET /analytics/congestion`, `/analytics/bottlenecks`.
* Evaluation (F20): `GET /evaluation/results?scenario_id&strategy` (mean, sd, n_seeds, 95 % CI per
  metric — negative results included), `GET /evaluation/artifacts` and
  `GET /evaluation/artifacts/{experiments|ml}/{name}.json` for downloads. Before results exist the
  endpoint returns 503 `RESULTS_UNAVAILABLE`: show the "No experiment results yet" state.
* Dataset provenance: `GET /network/metadata`.

### Features without a backend in Phase 2B
* F22 mixed-vehicle simulation, F23 emissions, F24 public transport: **future** (no data). Do not
  build UI for them beyond a "future work" note.

## 8. Polling and caching guidance

| Data | How |
|---|---|
| Network geometry, zones, signals, facilities, scenarios | fetch once per session (static per dataset version) |
| Traffic, alerts, network health | WebSocket; fall back to polling every 30 s if disconnected |
| Predictions | on demand when the slider moves; cache per (interval, horizon) |
| Impact jobs | poll the job every 3–5 s |
| Simulation | WebSocket frames; `GET /simulation/status` after reconnect |
| Twin comparisons | `comparison.progress` / `comparison.completed` on the `simulation` channel, or poll the job every 3–5 s |
| Evaluation results | fetch once; they change only when experiments are re-run |

Rate limit: 120 requests / minute per client by default (`RATE_LIMITED` with `Retry-After`).
