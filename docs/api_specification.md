# API Specification (contract for Phase 2+)

> **Superseded.** This was the Phase 1 plan, written before the backend existed. The implemented API is described by [`frontend_integration/openapi.json`](frontend_integration/openapi.json) (generated from the running code, 78 paths), real responses in [`frontend_integration/examples/`](frontend_integration/examples/), and the endpoint-to-feature map in [`../backend/docs/api_feature_mapping.md`](../backend/docs/api_feature_mapping.md). Interactive docs: `http://127.0.0.1:8900/api/v1/docs`.

Original status: **planned, not implemented**. All example values are **illustrative**.

## Conventions

* Base URL `http://127.0.0.1:8000`, JSON UTF-8. Times are ISO-8601 with offset (Asia/Dhaka). Units: m, s, km/h, veh/h, mm/h.
* `road_id` = `"{u}_{v}_{key}"`. Unknown ids -> 404 `UNKNOWN_ROAD`.
* **Auth**: read endpoints are public (rate limited, default 120 requests/min per client). Mutating admin endpoints (incidents, simulation control, experiments) require `Authorization: Bearer <TRANSITIQ_ADMIN_TOKEN>`; missing or invalid tokens get 401 / 403.
* Errors: `{"error": {"code": "STRING", "message": "human readable", "details": {...}}}` with 400/401/403/404/409/422/429/500/503.
* Every traffic payload carries `as_of` (state timestamp), `data_age_s` and `stale` (true if `data_age_s` > 600). Clients must show a stale warning.
* Coordinates must lie within the simulation bounding box (lat 23.752-23.786, lon 90.360-90.410; `sim_bbox_s_n_w_e` in `road_network_metadata.json`) and snap to the routable network within 400 m; otherwise 422 `OUT_OF_COVERAGE`.

## Endpoints

### GET /api/health
Purpose: liveness/readiness. Auth: none. Response `200 {"status": "ok", "version": "0.2.0", "network_loaded": true, "model_loaded": true, "simulation": "paused"}`; `503` if a component failed to load. Freshness: live.

### GET /api/network
Purpose: map geometry. Query: `scope=sim|full` (default sim), `format=geojson`. Response: GeoJSON FeatureCollection with properties `road_id, road_name, highway_class, lanes, free_flow_speed_kph, capacity_vph, length_m, oneway`. Static (cache with ETag). Errors: 400 for a bad scope.

### GET /api/traffic
Purpose: current edge states. Query: `road_ids` (optional comma list), `include_missing=true`. Response:
```json
{"as_of": "2026-09-02T08:35:00+06:00", "data_age_s": 12, "stale": false,
 "edges": [{"road_id": "4926544729_9993222692_0", "speed_kph": 18.4, "flow_vph": 1440, "queue_veh": 22.0,
            "congestion_level": 2, "travel_time_s": 51.3, "incident": null, "closed": false, "quality": "ok"}]}
```
Missing observations return `speed_kph: null, quality: "missing", estimate_kph, estimate_source: "history|neighbours|persistence"`.

### POST /api/routes
Purpose: route recommendation. Auth: none (rate limited). Request:
```json
{"origin": {"lat": 23.7745, "lon": 90.3655}, "destination": {"lat": 23.7792, "lon": 90.4005},
 "departure_time": "2026-09-02T08:30:00+06:00", "mode": "balanced", "alternatives": 3, "session_id": "anon-7f3a"}
```
Validation: `mode ∈ {fastest, balanced, cooperative}`; `alternatives` 1-5; departure within [now - 5 min, now + 2 h] of simulation time; `session_id` optional opaque string ≤ 64 chars (no personal data).
Response:
```json
{"as_of": "...", "stale": false, "recommended_index": 1, "fairness_fallback": false,
 "routes": [{"road_ids": ["..."], "geometry": {"type": "LineString", "coordinates": [[90.36, 23.77]]},
             "distance_m": 6313, "eta_s": 1260, "eta_free_flow_s": 620, "predicted_detour_pct": 0.0,
             "marginal_network_cost_s": 2310, "max_predicted_congestion": 2,
             "explanation": "Avoids predicted queue on Bijoy Sarani; +6 % travel time for you, -9 % added network delay"}]}
```
Errors: 422 `OUT_OF_COVERAGE`; 200 with `routes: [], reason: "NO_ROUTE"` when all paths are closed; 429 when rate limited. Latency target: P95 < 500 ms.

### GET /api/predictions
Query: `horizon_min ∈ {5, 15, 30}`, `road_ids` optional. Response: per edge `predicted_speed_kph`, `lower_kph`, `upper_kph`, `predicted_congestion_level`, `model: "xgboost|persistence|history"`, `reliability: "high|medium|low"` (low when inputs are missing or stale or an incident is active). Freshness: recomputed every simulation step.

### POST /api/simulation/start | /pause | /reset | /step
Auth: admin. `start` body: `{"scenario_id": "S04_road_accident", "seed": 42, "strategy": "transitiq|baseline|shortest|current_fastest|predicted_fastest", "adoption": 0.5, "speed": 10}`; `speed` = simulated seconds per wall second (1-600). `step` body: `{"intervals": 1}` (1-288). `reset` restores the seed-defined initial state (deterministic). Response: `{"run_id": "run_0007", "sim_time": "...", "state": "running|paused"}`. Errors: 409 when starting a running simulation; 404 for an unknown scenario.

### POST /api/incidents
Auth: admin. Body: `{"road_id": "...", "type": "minor_accident|major_accident|vehicle_breakdown|road_works|road_closure", "capacity_multiplier": 0.3, "start": "now|ISO", "duration_min": 45}`. Validation: multiplier in [0, 1] (0 = closure); duration 5-480 min. Response `201 {"incident_id": "INC-API-0003", ...}`. Takes effect at the next substep; routes exclude closed edges immediately.

### DELETE /api/incidents/{id}
Auth: admin. 204 on success; 404 for an unknown id.

### GET /api/analytics
Query: `run_id`, `metrics` (comma list from [evaluation.md](evaluation.md)), `window`. Response: time series and aggregates (TSTT, mean/P95 travel time, queues, throughput, detour distribution). CSV export via `Accept: text/csv`.

### POST /api/experiments, GET /api/experiments/{id}
Auth: admin. Body: `{"scenarios": ["S02_morning_rush"], "strategies": ["B", "D"], "seeds": [42, 43, 44], "adoption": [1.0]}`. Response `202 {"experiment_id": "exp_0002", "status": "queued"}`; GET returns status, progress and results with seed-level values plus mean ± sd. Long-running work runs in a background task; results go to SQLite and `experiments/results/`.

### WS /ws/traffic
Server pushes one frame per simulation step: `{"type": "frame", "sim_time": "...", "edges": [[sim_edge_index, speed_kph, queue_veh, congestion_level]], "kpis": {...}, "events": [...]}` (compact arrays, about 10 KB per frame). Clients reconnect with exponential backoff (1, 2, 4, ... 30 s) and request a full snapshot via `{"type": "resync"}`. Heartbeat ping every 15 s.
