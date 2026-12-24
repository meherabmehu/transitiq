# Phase 2A completion report: backend foundation

Date: 2026-12-24. Branch `phase-2a-backend-foundation` (git worktree `E:/transitiq-phase2a`),
based on `7b648b4` (origin/main, Phase 1.5). Local commits only; nothing pushed or merged.

## 1. Executive summary

Phase 2A built the dataset-independent backend foundation as a FastAPI modular monolith
under `backend/app/`. Working and tested: application factory with lifespan, layered
configuration with fail-fast production validation, standard error envelope, request ids,
timing, body size limit, request timeout, per-client rate limit, security headers, CORS,
bearer-token roles (digests only, fail closed), structured JSON logging with redaction,
in-process request metrics, SQLite + SQLAlchemy 2.x + Alembic with an infrastructure-only
baseline (admin audit log), liveness/readiness with real checks, and WebSocket
infrastructure (connection manager, event bus, typed envelope, heartbeat, limits, origin
check, graceful close). Fourteen domain extension points (service protocols, provisional
contracts, routers) answer 501 `NOT_IMPLEMENTED` until Phase 2B registers services.

Verification: 137 tests pass (`137 passed in 34.07s`); a real Uvicorn start served
liveness (200), readiness (200), a domain endpoint (501) and a WebSocket handshake
(`connection.ack`, `pong`) and was then stopped by PID. No dataset file was read.

## 2. Repository and architecture audit

* Before Phase 2A, `backend/` held only placeholder READMEs (`api/`, `routing/`, `analytics/`, `schemas/`, `services/`); no backend code existed. They were replaced (see the README's layout section for the mapping).
* Contract: `docs/api_specification.md` (envelope, bearer auth for mutating endpoints, 120 req/min, freshness fields, Asia/Dhaka offsets, `road_id` format). Architecture: `docs/architecture.md` §1, §10-12 (modular monolith, SQLite, PostgreSQL/PostGIS future only) and Phase 1.6 §13 (read-only from the Phase 1.6 working tree: module boundaries, `/ws/traffic`, `/ws/simulation`).
* Frontend needs: the 8 pages of `docs/frontend_product_plan.md`; features F01–F24 of `docs/feature_dataset_matrix.md` (both uncommitted Phase 1.6 files, read-only; not copied).
* Isolation: all writes inside `E:/transitiq-phase2a/backend/` plus the git-ignored `E:/transitiq-phase2a/.venv`. The Phase 1.6 working tree `E:/transitiq` was only read. No root file was modified.

## 3. Final backend directory structure

```text
backend/
  .env.example  .gitignore  README.md  alembic.ini  pytest.ini
  requirements.txt  requirements-dev.txt  requirements-lock.txt
  app/
    __init__.py            version 0.2.0
    main.py                create_app(), lifespan, middleware order
    core/                  config, container (DI), errors, logging, metrics,
                           rate_limit, security, timeutils
    middleware/            request_context.py, limits.py (body, timeout, rate limit)
    db/                    base.py (Base, AwareDateTime), database.py, session.py, models.py
    realtime/              events.py, bus.py, manager.py
    api/                   pagination.py, routes/{health,system,domains,realtime}.py
    domains/               base.py, registry.py, network.py, traffic.py, routing.py,
                           operations.py, simulation.py, analytics.py
  migrations/              env.py, script.py.mako, versions/0001_infrastructure_baseline.py
  tests/                   conftest.py, helpers.py, 9 test modules
  docs/                    api_conventions.md, api_feature_mapping.md,
                           architecture_decisions.md, phase_2b_integration.md, this report
```

## 4. Implemented modules

| Module | Category | Notes |
|---|---|---|
| `app/main.py` | working | factory, lifespan: engine init, optional auto-migrate, diagnostics; shutdown closes WebSockets (1001) and disposes the engine |
| `app/core/config.py` | working | `TRANSITIQ_*` settings, environments, production validation, safe summary |
| `app/core/errors.py` | working | envelope, handlers (HTTP, validation, app, unhandled), `ServiceNotImplementedError` |
| `app/core/security.py` | working | digest tokens, roles, `require_roles`, token CLI |
| `app/core/rate_limit.py` | working | sliding window, bounded clients, single process |
| `app/core/logging.py` | working | JSON/text formatter, request-id filter, redaction |
| `app/core/metrics.py` | working | counts, error counts, p50/p95/p99, in-flight, WS counters; future metrics `not_available` |
| `app/core/container.py` | working | DI container and `Depends` accessors |
| `app/middleware/*` | working | request context, security headers, body limit, timeout, rate limit |
| `app/db/*`, `migrations/` | working | engine/pool, session dependency, transaction helper, health, spatial check, migration status, Alembic baseline |
| `app/realtime/*` | working | envelope, channels, bus, manager |
| `app/api/pagination.py` | working | limit/offset model and page envelope |
| `app/domains/*` | interfaces + provisional contracts | protocols, repository protocols, contracts, placeholder services, registry |

## 5. API endpoints and contracts

Working endpoints:

| Method and path | Auth | Purpose |
|---|---|---|
| `GET /api/health` | public | unversioned liveness alias (`network_loaded=false`, `model_loaded=false`, `simulation="not_available"`) |
| `GET /api/v1/health/live` | public | liveness |
| `GET /api/v1/health/ready` | public | database, migrations, spatial, dataset registry presence, WebSocket, auth, service registry; 503 when a required check fails |
| `GET /api/v1/system/services` | public | domain service status |
| `GET /api/v1/system/metrics` | operator/admin | real request metrics |
| `GET /api/v1/system/audit-log` | admin | paginated audit log |
| `POST /api/v1/system/test-events` | admin | publish `infrastructure.test` event (audited) |
| `WS /api/v1/ws`, `WS /api/v1/ws/{channel}` | public | real-time infrastructure |
| `/api/v1/openapi.json`, `/docs`, `/redoc` | public (off in production) | OpenAPI |

Provisional contracts returning 501 (validation and auth run first):
`GET /network`, `GET /network/roads/{road_id}`, `GET /traffic`, `GET /predictions`,
`POST /routes`, `POST /routes/alternatives`, `POST /optimization/plans` (traffic operator),
`POST /impact/diversions` (traffic operator), `GET /demand`, `GET /analytics`,
`POST /experiments` (admin), `GET /experiments/{id}` (admin), `GET /evaluation/results`,
`GET /incidents`, `POST /incidents` (traffic operator), `DELETE /incidents/{id}` (traffic
operator), `POST /emergency/requests` and `GET /emergency/requests/{id}` (emergency operator),
`GET /alerts`, `GET /scenarios`, `GET /simulation/status`, `POST /simulation/{start,pause,reset,step}` (admin).
All under `/api/v1`. Conventions: [api_conventions.md](api_conventions.md).

## 6. Configuration

pydantic-settings, prefix `TRANSITIQ_`, `backend/.env` optional. Groups: application
(name, version, environment, debug, prefix, host, port, docs), database (URL, pool size,
overflow, timeout, recycle, echo, auto-migrate), HTTP (CORS, credentials, body limit,
timeout, HSTS), auth tokens, rate limit (requests, window, max clients, forwarded-for
trust), logging (level, format), WebSocket (enabled, max connections, heartbeat, max
message bytes, queue size), future dataset paths (project root, registry path, required
flag), feature flags (test events, metrics endpoint). Production fails fast on debug,
wildcard CORS, missing admin digest, in-memory DB; docs off unless explicitly enabled.
`.env.example` has no secrets.

## 7. Database infrastructure

SQLAlchemy 2.1 sync engine with `pool_pre_ping`, configurable pool, SQLite pragmas
(`foreign_keys=ON`), `StaticPool` for in-memory test DBs; per-request session (commit /
rollback / re-raise); `Database.transaction()`; `SELECT 1` health check reporting only the
error class; migration status vs Alembic head; spatial check `not_applicable` on SQLite
(PostGIS query only for PostgreSQL URLs; no driver installed). Alembic baseline `0001`
creates `admin_audit_log` (reversible; upgrade/downgrade tested; models ↔ migration diff
tested empty). No dataset tables.

## 8. Security foundations

Digest-only bearer tokens, constant-time comparison over all digests, no defaults, fail
closed (`AUTH_NOT_CONFIGURED`), roles with admin superset, auth before validation, 401 with
`WWW-Authenticate`, 403 with required roles, token length cap; rate limit 429 with
`Retry-After`; security headers and `Cache-Control: no-store`; configurable CORS; 413 for
declared and streamed bodies; 500 responses without internals (`FastAPI(debug=False)`
fixed); validation errors never echo input; log redaction of authorization, token,
password, secret, cookie, API-key and digest fields and of `Bearer …` / `token=` text; query
strings are not logged; WebSocket origin check.

## 9. Real-time infrastructure

Connection manager with connection cap (1013), origin check (1008), text-only frames
(1003), size limit (1009), bounded per-connection queue (drops counted), heartbeat,
subscribe/unsubscribe/ping, typed envelope (`event_id`, `type`, `channel`, `emitted_at`,
`payload`, `test`), graceful close 1001 on shutdown. Event bus publishes to channels
`traffic, alerts, incidents, closures, routes, emergency, simulation, network_health`.
Only admin-published `infrastructure.test` events (`test: true`, payload states it carries
no traffic data) exist.

## 10. Testing results

Command (from `backend/`): `../.venv/Scripts/python.exe -m pytest -q`.
Result of the last run before this report: **`137 passed in 34.07s`**, 0 failed, 0 skipped, 0 warnings
(the single Starlette httpx deprecation warning is filtered, ADR-011).

| Module | Tests | Covers |
|---|---|---|
| `test_config.py` | 18 | defaults, env prefix, parsing, production failures, token validation, safe summary |
| `test_app_health.py` | 10 | factory, lifespan, liveness, alias, readiness ok / migrations missing / DB unreachable, registry presence, required registry, OpenAPI, production docs off |
| `test_errors_and_domains.py` | 40 | 404/405/422/500 envelopes, invalid JSON, naive timestamps, extra fields, query/path validation, 501 for 14 public and 12 protected domain operations |
| `test_middleware.py` | 14 | request id, timing, body limit (length and chunked), timeout 504, rate limit 429, limiter unit, security headers, HSTS, CORS, metrics |
| `test_security.py` | 15 | 401 missing/invalid/malformed/oversized, 403 wrong role, fail closed, auth before validation, metrics roles, redaction, log output |
| `test_database.py` | 9 | migrations up/down, model/migration parity, transaction rollback, request-session rollback, aware datetimes, health, audit pagination, in-memory DB |
| `test_dependency_injection.py` | 4 | dependency override, registry injection, broken service status, container isolation |
| `test_websocket.py` | 21 | ack, subscribe + test event delivery + audit, pre-subscribed filtering, unsubscribe, error events, heartbeat, 1009, 1003, max connections 1013, origin 1008, unknown channel, disconnect, shutdown 1001, admin-only publishing, feature flags, bus |

Smoke test (real server): Uvicorn on a free local port with development settings and a
temporary SQLite file in the session scratch directory: `GET /api/v1/health/live` → 200,
`GET /api/v1/health/ready` → 200 (`ready`), `GET /api/v1/traffic` → 501, WebSocket
`/api/v1/ws/traffic` → `connection.ack` with `["traffic"]`, ping → `pong`. The server was
stopped by its own PIDs and confirmed gone. (A first attempt on port 8765 failed to bind
because another process already used that port; that process was not touched.) The forced
stop did not exercise graceful shutdown on the real server; the 1001 close path is covered
by `test_shutdown_closes_connections_with_1001`.

Not run: the repository's root Phase 1 test suite (`tests/`), which needs the data-layer
packages and is outside the backend scope; no load tests (by design, resources reserved
for Phase 1.6).

## 11. Frontend integration readiness

Ready now: base URL and versioning, OpenAPI document for client generation, error
envelope, request ids, CORS for the Vite dev origins, rate-limit headers, health/readiness
for the "API unreachable" banner, service status for "not available" states, WebSocket
connection/subscription protocol and reconnect testing with test events. Domain pages can
be built against the provisional contracts and must handle 501 as "not available yet".
Page-by-page mapping: [api_feature_mapping.md](api_feature_mapping.md).

## 12. Dependencies and versions

Runtime (`requirements.txt`): fastapi 0.168.4, starlette 1.11.2, pydantic 2.14.4,
pydantic-settings 2.16.4, uvicorn 0.58.0, websockets 17.4, SQLAlchemy 2.1.10, alembic 1.20.1.
Dev (`requirements-dev.txt`): pytest 9.2.0, httpx 0.29.0. Full freeze (30 packages, incl.
transitive opentelemetry-api 1.46.2, anyio 4.16.0, pydantic_core 2.50.5):
`requirements-lock.txt`. Python 3.12.10. `pip check`: no broken requirements.

## 13. Architecture decisions

See [architecture_decisions.md](architecture_decisions.md): ADR-001 factory + DI container,
ADR-002 SQLite + sync SQLAlchemy + Alembic, ADR-003 no dataset tables, ADR-004 in-memory
rate limiter, ADR-005 digest bearer tokens without JWT, ADR-006 in-process bus + WS
manager, ADR-007 pure ASGI middleware, ADR-008 fixed +06:00 offset, ADR-009 `/api/v1`
versioning, ADR-010 no Dockerfile (daemon not running; build unverifiable), ADR-011
dependency versions and the httpx/httpx2 note, ADR-012 501 instead of placeholder data.

## 14. Known limitations

* Rate limiter, metrics, event bus and WebSocket manager are per process; multiple workers do not share state.
* Timeout cannot interrupt a sync endpoint already running in a worker thread (response replaced by 504; thread finishes).
* WebSocket channels are unauthenticated (only test events exist); per-channel auth is open.
* Token rotation needs a restart; no token expiry.
* SQLite: single-writer; adequate for the planned audit/incident/run volumes, not for high write concurrency.
* Asia/Dhaka is a fixed offset (correct for 2010 onwards).
* Readiness checks registry presence only, not dataset version, checksums or validation status.
* Long lines and style were checked with a temporary linter run (removed afterwards); no lint config is committed.

## 15. Unimplemented functionality

All Phase 2B domain behaviour: dataset loading, graph, traffic state, predictions, routing
(strategies A–F), alternatives, coordination/optimization, network impact, demand analysis,
incident storage and effects, emergency routing (E1–E3), simulation control and replay,
alerts, analytics, experiments, evaluation, CSV export, dataset metadata endpoint,
`OUT_OF_COVERAGE` / `UNKNOWN_ROAD` checks, WebSocket `frame` and `resync`, real values for
the `not_available` metrics, Dockerfile, load testing.

## 16. Phase 2B integration requirements

See [phase_2b_integration.md](phase_2b_integration.md): implement the protocols in
`app/domains/*`, register implementations under the same domain names, add Alembic
migrations for incidents/runs/results, publish real events through the bus, extend
readiness with dataset version/validation checks, freeze each provisional contract when it
is bound to verified columns, and replace the corresponding 501 tests with behaviour tests.

## 17. Git branch and commit hashes

Branch `phase-2a-backend-foundation`, base `7b648b4`. Commits (none carries a trailer):

| Hash | Message |
|---|---|
| `fbed3be` | initialize modular backend foundation |
| `dc5b762` | add backend middleware, error handling and security foundations |
| `e84b663` | prepare database and migration infrastructure |
| `c56a08e` | add realtime websocket infrastructure |
| `7608f16` | add domain extension points and provisional contracts |
| `537f22b` | implement application factory, health endpoints and api routes |
| `8bd779f` | add backend foundation tests |
| `20247de` | document backend setup and integration contracts |
| this commit | add phase 2a completion report |

Not pushed, not merged.

## 18. Exact startup and testing commands

```powershell
cd E:/transitiq-phase2a/backend
../.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
../.venv/Scripts/python.exe -m alembic upgrade head
../.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
../.venv/Scripts/python.exe -m pytest -q
```

Liveness: `http://127.0.0.1:8000/api/v1/health/live`; docs: `http://127.0.0.1:8000/api/v1/docs`.

## 19. Remaining blockers

None for Phase 2A. For Phase 2B: explicit authorisation, the final Phase 1.6 dataset
contracts (registry, manifests) committed, and the branch integration decision (this branch
is based on `7b648b4` and does not contain the uncommitted Phase 1.6 work).

## 20. Readiness recommendation

**The backend foundation is ready for Phase 2B integration**, with the limitations in §14.
The infrastructure parts are working and tested; the domain layer is interfaces and
provisional contracts only. Starting Phase 2B and integrating this branch with the Phase 1.6
work both need explicit authorisation.
