# Backend architecture decisions (Phase 2A)

Each record: context, decision, consequence. Status of all records: accepted for Phase 2A.

## ADR-001: Modular monolith with an application factory

* Context: `docs/architecture.md` fixes one FastAPI process plus the React SPA.
* Decision: `app.main.create_app(settings=None, *, registry=None)` builds the app; a `ServiceContainer` on `app.state.container` holds settings, database, service registry, event bus, connection manager, metrics, rate limiter and authenticator. Endpoints reach collaborators only through `Depends` accessors (`app/core/container.py`, `app/api/routes/domains.py`).
* Consequence: every test builds an isolated app; Phase 2B swaps services by registering them, without touching routers. Start with `uvicorn app.main:create_app --factory`.

## ADR-002: SQLite with synchronous SQLAlchemy 2.x and Alembic

* Context: the approved store for runs, incidents and results is SQLite. PostgreSQL/PostGIS is only a future scaling path.
* Decision: SQLAlchemy 2.x sync engine, per-request session dependency (commit on success, rollback on error), `Database.transaction()` helper, Alembic for every schema change. The URL is configurable; no PostgreSQL driver is installed. In-memory SQLite uses `StaticPool`; Alembic reuses the app connection.
* Consequence: sync DB work runs in FastAPI's thread pool. Moving to PostgreSQL needs a driver and a check of the migrations, not a code rewrite. The spatial check reports `not_applicable` on SQLite and calls `postgis_version()` only for a PostgreSQL URL.

## ADR-003: No dataset tables in Phase 2A

* Context: incident, run and result columns depend on dataset contracts that Phase 1.6 is still finalising.
* Decision: the baseline migration `0001` creates only `admin_audit_log` (backend-owned, reversible).
* Consequence: Phase 2B adds its own migrations for incidents, runs and results.

## ADR-004: In-memory sliding-window rate limiter

* Context: the specification asks for 120 requests/min per client; Redis is not approved.
* Decision: thread-safe in-process sliding-window limiter keyed by client IP (`X-Forwarded-For` only if explicitly trusted), bounded number of tracked clients, liveness and preflight exempt.
* Consequence: correct for one process only. With several workers each worker counts separately. Production path: a shared store.

## ADR-005: Bearer tokens from configuration, no JWT

* Context: the specification uses a static admin bearer token; no user accounts exist; JWT libraries would add a dependency and key management without a use case.
* Decision: tokens configured as SHA-256 digests with a name and a role; constant-time comparison against every digest; no default token or account; fail closed (401 `AUTH_NOT_CONFIGURED`) when none is configured; roles `public`, `traffic_operator`, `emergency_operator`, `admin` (admin satisfies all).
* Consequence: rotation = change config and restart. Tokens are long random values, so an unsalted SHA-256 digest is adequate (it is not a password hash). WebSocket channels are currently public (they carry only test events); per-channel auth is a Phase 2B decision.

## ADR-006: In-process event bus and WebSocket manager

* Context: the specification plans `/ws/traffic` frames from the in-process simulator.
* Decision: async `EventBus` (publish from the event loop; threads use `anyio.from_thread.run`) feeding a `ConnectionManager` with per-connection bounded queues, heartbeat, size limit, connection cap, origin check and a typed envelope. Only `infrastructure.test` events (`test: true`) are publishable, by an admin.
* Consequence: single process. A slow client loses events when its queue is full (counted in metrics) instead of blocking the publisher. A broker is the multi-process path.

## ADR-007: Pure ASGI middleware

* Decision: request context, body limit, timeout and rate limit are pure ASGI middleware (no `BaseHTTPMiddleware`). Order, outermost first: request context (id, timing, logs, metrics, security headers, last-resort 500), CORS, rate limit, body limit, timeout, application.
* Consequence: streaming and WebSockets are unaffected; 413/429/504 responses still carry request ids, security and CORS headers. `FastAPI(debug=False)` is fixed so tracebacks never reach clients whatever `TRANSITIQ_DEBUG` says.
* The timeout answers 504 and cancels the handler task; a sync endpoint already running in a worker thread cannot be interrupted (its result is discarded). Requires the asyncio loop.

## ADR-008: Asia/Dhaka as a fixed UTC+06:00 offset

* Context: Windows Python has no tz database; `zoneinfo` would need the extra `tzdata` package.
* Decision: `timezone(timedelta(hours=6), "Asia/Dhaka")`. Bangladesh has used UTC+06:00 without daylight saving since 2009-12-31; all project data is from 2026.
* Consequence: dates before 2010 would be off during the 2009 DST period; not relevant here.

## ADR-009: URL versioning

* Decision: `/api/v1` prefix (configurable); `/api/health` kept as unversioned alias because the specification names it; WebSockets under `/api/v1/ws`.
* Consequence: the specification's unversioned paths (`/api/traffic`, `/ws/traffic`) map one-to-one to `/api/v1/...`.

## ADR-010: No Dockerfile in Phase 2A

* Context: `docker --version` reports Docker 29.8.0, but the Docker daemon was not running (`docker info` failed to reach the engine) and starting Docker Desktop would compete for the ~1.7 GB free RAM used by the Phase 1.6 simulation jobs.
* Decision: no Dockerfile, because it could not be verified by a build. The architecture already lists Docker Compose as optional.
* Consequence: deployment is `uvicorn` as documented in the README; a Dockerfile can be added once it can be built and run.

## ADR-011: Dependency choices and versions

* FastAPI 0.168.4, Starlette 1.11.2, Pydantic 2.14.4, pydantic-settings 2.16.4, Uvicorn 0.58.0, websockets 17.4 (Uvicorn's WebSocket protocol implementation, needed for real WebSocket serving), SQLAlchemy 2.1.10, Alembic 1.20.1; tests: pytest 9.2.0, httpx 0.29.0. `pip check`: no broken requirements. FastAPI 0.168.4 requires `starlette>=1.6.0` and `pydantic>=2.9.0`, both satisfied.
* FastAPI 0.168 depends on `opentelemetry-api` (installed transitively). No OpenTelemetry SDK or exporter is installed, so it is a no-op; no telemetry leaves the process.
* Starlette 1.x warns that its TestClient prefers `httpx2` over `httpx`. The approved stack names httpx, so httpx is kept and that single warning is filtered in `pytest.ini`. Switching to httpx2 is a small, separate change if wanted.
* No Redis, Celery, JWT, Prometheus or `tzdata` dependency.

## ADR-012: Domain extension points return 501, never placeholders

* Decision: every future domain has a service `Protocol`, provisional Pydantic contracts (OpenAPI `x-contract-status: provisional`, `extra="forbid"`), and an `Unavailable*` service registered by default that raises `ServiceNotImplementedError` → 501 `NOT_IMPLEMENTED` with `domain`, `dependency` and `operation`.
* Consequence: the frontend can integrate against real routes, validation and errors now; readiness reports each service as `not_implemented`; no fabricated data exists to be mistaken for results.
