# Security and reliability report (Phase 2B, platform workstream)

Scope: WebSocket authentication and authorization, real-server lifecycle, incident and
simulation services' failure handling, containerization, single-process limits. All
numbers below were measured on the development machine (Windows 11, 8 cores / 16 GB,
shared with other long-running experiment jobs, so timings are pessimistic and noisy).

## 1. HTTP authentication (unchanged from Phase 2A, extended additively)

* Bearer tokens configured only as SHA-256 digests (`TRANSITIQ_AUTH_TOKENS`); no default
  tokens; constant-time comparison against every digest; fail closed (401
  `AUTH_NOT_CONFIGURED`) when no token is configured. Roles: `traffic_operator`,
  `emergency_operator`, `admin` (admin satisfies every requirement).
* Additions in `app/core/security.py` (additive, no behaviour change for HTTP):
  `role_satisfies(principal, roles)` and `authenticate_token(authenticator, token)` (returns
  `(principal, code)` without raising; used by the WebSocket manager).
* Static tokens have no expiry in the configuration model (`TokenConfig` has no
  `expires_at`); rotation = change the digest list and restart (restart closes every
  WebSocket with 1012/1001). WebSocket sessions get their own maximum age (section 2).

## 2. WebSocket security

Files: `app/realtime/manager.py` (lifecycle), `app/realtime/protocol.py` (message schema),
`app/realtime/permissions.py` (channel rules), `app/realtime/settings.py` (limits),
`app/api/routes/realtime.py`. Tests: `tests/test_websocket.py` (21, Phase 2A behaviour
kept), `tests/test_websocket_auth.py` (30).

### 2.1 Authentication

* **First-message token, never the URL.** Query strings are written to access logs and
  proxy logs; browsers cannot set an `Authorization` header on WebSocket upgrades. A
  client authenticates by sending `{"type": "auth", "token": "..."}` as its **first**
  message within `TRANSITIQ_WS_AUTH_TIMEOUT_S` (default 5 s). A `?token=` query parameter
  is ignored (tested).
* Connections start **anonymous** (public role); public channels need no token, matching
  the public REST reads.
* Failures and close codes (all tested):

| Situation | Error event code | Close code |
|---|---|---|
| invalid token | `UNAUTHORIZED` | 4401 |
| auth not configured on the server | `AUTH_NOT_CONFIGURED` | 4401 |
| auth message not first, or after the deadline | `AUTH_WINDOW_CLOSED` | 1008 |
| protected channel path (`/ws/emergency`) without auth in time | `AUTH_TIMEOUT` | 4408 |
| protected channel path, role not allowed | `FORBIDDEN` | 4403 |
| session older than `TRANSITIQ_WS_SESSION_MAX_AGE_S` (1 h) | `SESSION_EXPIRED` | 4401 |
| re-auth with a different identity | `IDENTITY_CHANGE` | 1008 |

  Re-authentication with the same identity refreshes the session (tested).
* **Redaction**: the token is hashed and discarded; it is never logged, never echoed in
  error events (pydantic errors are reported as locations and error types only, without
  input values) and has `repr=False` in the message model. Tests capture the
  `transitiq.realtime` log records of a valid and an invalid authentication and assert
  that the token string appears in neither the logs nor the events. Log records carry
  only connection id, principal name, role and client IP.

### 2.2 Channel authorization

| Channel | Readers | Reason |
|---|---|---|
| `traffic`, `alerts`, `routes`, `network_health` | anyone | same data as public REST reads |
| `closures` | anyone | road users need closures; payload has no actor names |
| `incidents` | traffic_operator, emergency_operator, admin | operator stream: actor names, template ids, scheduled (future) incidents |
| `simulation` | traffic_operator, emergency_operator, admin | counterfactual frames could be mistaken for real conditions; heaviest stream |
| `emergency` | emergency_operator, admin | emergency vehicle requests are sensitive |

`subscribe` to a channel the principal may not read returns an `error` event
(`UNAUTHORIZED` for anonymous clients, `FORBIDDEN` for an insufficient role, with the
required roles) and keeps the permitted subscriptions; the connection stays open. Events
are delivered only to the subscribed set, so nothing leaks to unauthorised connections
(publish to `emergency` with an anonymous subscriber present: 0 deliveries, tested).

### 2.3 Message schema and limits

* Messages: JSON objects, `type` in `auth | subscribe | unsubscribe | ping` (`action` is
  accepted as the Phase 2A alias); pydantic models with `extra="forbid"`; channels must be
  known (`UNKNOWN_CHANNEL`), non-empty and at most 8. Malformed messages get an `error`
  event and the connection survives (7 malformed cases tested).
* Inbound size: `TRANSITIQ_WS_MAX_MESSAGE_BYTES` (4096) -> close 1009; binary frames ->
  1003; inbound rate: `TRANSITIQ_WS_MAX_MESSAGES_PER_MINUTE` (120) -> `RATE_LIMITED`, 1008.
* Connection limits: global `TRANSITIQ_WS_MAX_CONNECTIONS` (100); anonymous connections
  per client IP `TRANSITIQ_WS_MAX_ANONYMOUS_PER_IP` (20); concurrent connections per token
  `TRANSITIQ_WS_MAX_PER_PRINCIPAL` (5); all close with 1013 and a `TOO_MANY_CONNECTIONS`
  event (tested). Origin allow-list = CORS origins (1008 otherwise).
* Behind a reverse proxy the client IP is the proxy's unless the proxy is trusted; the
  per-IP limit then becomes a global anonymous limit (documented limitation).

### 2.4 Heartbeat and stale connections

* Heartbeat event every `ws_heartbeat_interval_s` (15 s) with `reply_with: {"type":"ping"}`.
* A client that sends nothing for `TRANSITIQ_WS_IDLE_TIMEOUT_S` (120 s, 0 disables) gets
  `IDLE_TIMEOUT` and close 4408; its tasks are cancelled and its subscriptions removed
  (tested: active count returns to 0; a pinging client stays connected).
* Slow consumers: the per-connection send queue is bounded (100); after
  `TRANSITIQ_WS_MAX_SLOW_DROPS` (200) consecutive drops the connection is closed with 1013.
  Dropped events are counted in `/system/metrics`.
* Transport-level dead peers are also detected by uvicorn's WebSocket ping (default 20 s).

## 3. Lifecycle with a real server process

Test: `tests/test_server_lifecycle.py` (runs in the normal suite, about 8 s). It starts
`python -m uvicorn app.main:create_app --factory` on a free port with a temporary SQLite
database and random test tokens, waits for `/api/v1/health/live` (200) and
`/api/v1/health/ready` (200), opens a real WebSocket (`websockets` client), authenticates
as admin, subscribes to `incidents`, then sends **CTRL_BREAK_EVENT** to the server's
process group (started with `CREATE_NEW_PROCESS_GROUP`; uvicorn handles it as SIGBREAK).

Verified from the server's JSON log, in this order:

1. `Shutting down` (uvicorn stops accepting connections),
2. the open WebSocket is closed by uvicorn with **1012** (service restart) and the
   manager's teardown runs (`websocket disconnected`, `active: 0`: sender, heartbeat and
   auth-deadline tasks cancelled),
3. lifespan shutdown: `websocket connections closed` (`closed: 0`, nothing left; it would
   close remaining connections with 1001), then `shutdown complete` (logged after
   `Database.dispose()` in `app.main.lifespan`),
4. `Application shutdown complete`, `Finished server process`.

Also asserted: no `Traceback` in the log, the token never appears in the log, shutdown
took well under 20 s (measured: see section 7). The exit code is 3 on Windows: uvicorn
>= 0.29 re-raises the captured signal after a clean shutdown (POSIX: -SIGINT).

Shutdown order in `app/main.py`: WebSocket connections are closed, then every runtime service
that has a `close()` method is stopped (simulation worker, diversion-impact job pool), then the
database is disposed; each step is logged ("service stopped", "database disposed").

## 4. Failure handling

* Incidents: unknown road 404 `UNKNOWN_ROAD`; unknown template 404; network-wide weather
  template refused 422; missing fields 422 with the list; updates to cleared incidents and
  double clears 409. All writes run in one transaction with their audit row (incident row
  and audit row commit or roll back together). Missing incident library -> status
  `degraded`, template use 503 `DATASET_UNAVAILABLE`.
* Real-time publishing is best effort (`app/realtime/publish.py`): from the event loop, an
  AnyIO worker thread (sync endpoints) or a plain thread (simulation worker); failures are
  counted, never raised into the request. REST stays the source of truth.
* Simulation: any exception in the worker sets state `failed` with the error text
  (500 chars max), publishes `simulation.failed`, and the service reports `degraded`; the
  API keeps serving (tested with a failing network setup). Conflicting commands give 409.
* Data runtime: optional services are built independently by `app/services/runtime.py`
  (lead), so a failing incident or simulation service leaves only its own domain at 501.

## 5. Containerization

`Dockerfile` and `.dockerignore` at the **repository root**: the backend imports the
canonical engine (`scripts/`), reads `config/` and the committed `datasets/` relative to
the project root, so the build context must be the root.

* `python:3.12-slim`; pinned `backend/requirements.txt` + the root `requirements.txt` pins
  minus development-only tools (osmnx, matplotlib, requests, pytest).
* Non-root user `transitiq` (uid 10001); writable state only in the `/app/backend/var`
  volume (SQLite database, simulation results).
* Committed datasets are copied; the three large local-only Parquet tables
  (`historical_traffic`, `traffic_features`, `traffic_targets`; gitignored) are excluded
  and mounted read-only at run time (commands in the Dockerfile header). Raw downloads
  other than the POI file needed by the zone model are excluded.
* Single uvicorn worker (`--workers 1`), exec-form CMD so SIGTERM reaches uvicorn,
  `--timeout-graceful-shutdown 20`, HTTP health check on `/api/v1/health/live`.
* **Status: unverified.** `docker version` shows client 29.8.0, but the Docker Desktop
  engine is not running on this machine (`dockerDesktopLinuxEngine` pipe missing); per
  instructions no time was spent repairing it. The image has not been built or run.

## 6. Single-process limitation (no distributed claims)

Verified configuration: **one process, one uvicorn worker**. These components are
process-local and would be wrong with several workers or replicas:

| Component | Process-local state | Effect with N workers |
|---|---|---|
| `SlidingWindowRateLimiter` | per-client request windows | each worker allows the full budget (N x limit) |
| `MetricsRegistry` | counters, latency samples | each scrape sees one worker |
| `EventBus` + `ConnectionManager` | subscribers, connections, per-principal / per-IP counts | an event published in worker A never reaches clients of worker B; connection limits are per worker |
| routing assignment ledger (lead) | assigned flows | each worker assigns independently |
| `ReplayClock` | replay anchor | workers drift apart |
| simulation service | the single run and its worker thread | each worker has its own twin |
| incident effect cache | 60 s per-minute cache | consistent (SQLite is shared) but slightly stale per worker |

Outline of a shared-state design (not implemented):

* **Redis pub/sub** (or Redis Streams for replay) as the event bus: services publish
  envelopes to `transitiq:events:<channel>`; every worker subscribes and fans out to its
  local WebSocket clients. Streams give `resync` from a last event id.
* **Rate limiting** in Redis: sliding window with a sorted set per client or a token
  bucket in a Lua script (atomic), keyed by client id.
* **Connection limits**: `INCR`/`DECR` with expiry per principal and per IP (`SET` with a
  heartbeat-refreshed TTL to clean up after a crashed worker).
* **Metrics**: Prometheus multiprocess mode or push to a collector instead of in-memory
  counters.
* **Simulation and assignment ledger**: a single dedicated worker process (job queue,
  e.g. Redis + RQ/Arq) owns the twin; API workers send commands and read state from
  Redis; the ledger becomes a Redis hash with atomic increments.
* **SQLite** -> PostgreSQL for concurrent writers.

## 7. Measured numbers

| Quantity | Value | Conditions |
|---|---|---|
| Real-server lifecycle test | start to health ~2-4 s; CTRL_BREAK to process exit 0.33 s (one run), whole test 8-11 s | temp SQLite, data services disabled |
| Simulation network setup (`Setup`, k-shortest paths) | 25.5 s idle (16:00 run); 79-113 s under contention (18:30 runs) | built once per process, cached |
| Engine construction (`QueueModelV2`) | 0.15 s | |
| Twin step, one 5-min interval | 62-73 ms idle (5 night intervals, 16:00); mean 303 ms, p95 437 ms, max 753 ms under contention (S02, 132 intervals 00:00-11:00; 07:00-11:00 mean 317 ms) | 517 edges, 1,680 paths, incl. demand and KPIs |
| Conservation residual | max 2.2e-11 vehicles over 132 intervals (S02) | tests assert < 1e-6 |
| Maximum pacing | speed 600 = 1 interval per 0.5 s; at the measured step times the worker keeps pace except on outliers (it then runs late, no backlog) | |
| `simulation.frame` size | < 20 KB JSON (asserted) | 3 x 517 floats + KPIs |
| Storage benchmark | see `storage_benchmark.md` (Parquet day 15 ms, interval 16 ms, road-30-days 244 ms) | |
| Backend test suite | 267 passed in 341 s (with contention; the simulation module builds the setup once) | |

## 8. Integration notes

* `app/services/runtime.py` already calls `build_incident_service(ctx, container.database,
  container.event_bus)` and `build_simulation_service(ctx, container.event_bus,
  rt.services.get("incidents"), settings)`; both factories match those signatures.
* Shutdown: the `app/main.py` lifespan stops the simulation worker (and any other runtime
  service with `close()`) and logs the database disposal (section 3).
* The simulation service makes `scripts.*` importable itself (`ensure_engine_importable`)
  because uvicorn run from `backend/` does not have the repository root on `sys.path`.
