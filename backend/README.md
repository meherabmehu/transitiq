# TransitIQ backend (Phase 2A foundation)

Modular-monolith FastAPI application (one process; see `docs/architecture.md`). Phase 2A
delivers **dataset-independent infrastructure only**: configuration, error handling,
middleware, security, database and migrations, observability, WebSocket infrastructure,
and extension points for the Phase 2B domain services.

What works today and what does not:

| Category | Contents |
|---|---|
| Working | health/readiness, configuration and production validation, error envelope, request ids, timing, body limit, timeout, rate limit, security headers, CORS, bearer-token roles, structured logs with redaction, request metrics, admin audit log (SQLite), Alembic migrations, WebSocket connection manager + event bus with labelled test events |
| Provisional contracts | all domain request/response models (`app/domains/*`), marked `x-contract-status: provisional` in OpenAPI |
| Not implemented (HTTP 501) | network, traffic, predictions, routes, alternatives, optimization, network impact, demand, incidents, emergency, scenarios/simulation, alerts, analytics, experiments/evaluation |

No endpoint returns fabricated traffic data, predictions or routes.

Documentation: [docs/api_conventions.md](docs/api_conventions.md),
[docs/api_feature_mapping.md](docs/api_feature_mapping.md),
[docs/architecture_decisions.md](docs/architecture_decisions.md),
[docs/phase_2b_integration.md](docs/phase_2b_integration.md),
[docs/phase_2a_completion_report.md](docs/phase_2a_completion_report.md).
The API contract remains the repository's `docs/api_specification.md`.

## Setup

Requires Python 3.12. All commands run from `backend/`. Windows paths are shown; on
Linux/macOS use `../.venv/bin/python`.

```powershell
# from the repository root
py -3.12 -m venv .venv
cd backend
../.venv/Scripts/python.exe -m pip install -r requirements-dev.txt   # runtime + test deps
# runtime only: ../.venv/Scripts/python.exe -m pip install -r requirements.txt
```

`requirements.txt` / `requirements-dev.txt` hold exact pins of the direct dependencies;
`requirements-lock.txt` is the full `pip freeze` of the verified environment.

## Configuration

Settings come from `TRANSITIQ_*` environment variables or `backend/.env`
(copy `.env.example`; never commit `.env`). Key settings:

| Variable | Default | Notes |
|---|---|---|
| `TRANSITIQ_ENVIRONMENT` | `development` | `development`, `test`, `production` |
| `TRANSITIQ_DATABASE_URL` | `sqlite:///./var/transitiq.db` | relative to the start directory |
| `TRANSITIQ_DB_AUTO_MIGRATE` | `false` | `true` runs `alembic upgrade head` at startup |
| `TRANSITIQ_AUTH_TOKENS` | `[]` | JSON list of `{"name","role","sha256"}`; digests only |
| `TRANSITIQ_CORS_ORIGINS` | Vite dev origins | comma list or JSON list |
| `TRANSITIQ_RATE_LIMIT_REQUESTS` / `_WINDOW_S` | `120` / `60` | per client, per process |
| `TRANSITIQ_DOCS_ENABLED` | unset | unset = on outside production, off in production |

Full list with comments: `.env.example` and `app/core/config.py`.

Production refuses to start (validation error) when debug is on, CORS contains `*`, no
admin token digest is configured, or the database is in-memory.

Create a token (prints the token once and the config entry holding its digest):

```powershell
../.venv/Scripts/python.exe -m app.core.security generate --name admin-1 --role admin
```

## Database

```powershell
../.venv/Scripts/python.exe -m alembic upgrade head      # apply migrations
../.venv/Scripts/python.exe -m alembic current           # show the revision
../.venv/Scripts/python.exe -m alembic downgrade base    # remove the baseline
```

The only table is `admin_audit_log` (backend-owned, dataset-independent).

## Run

```powershell
../.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

`--no-access-log` because the application writes its own structured access log with
request ids. Endpoints:

* Liveness: `GET /api/v1/health/live` (alias `GET /api/health`)
* Readiness: `GET /api/v1/health/ready` (503 until migrations are applied)
* OpenAPI: `/api/v1/openapi.json`, Swagger UI `/api/v1/docs`, ReDoc `/api/v1/redoc` (disabled in production unless `TRANSITIQ_DOCS_ENABLED=true`)
* WebSocket: `ws://127.0.0.1:8000/api/v1/ws` or `ws://127.0.0.1:8000/api/v1/ws/{channel}`

## Tests

```powershell
../.venv/Scripts/python.exe -m pytest            # from backend/
```

Tests use temporary SQLite files, random per-run tokens and no dataset files.

## Package layout and ownership

| Path | Responsibility | Owner |
|---|---|---|
| `app/main.py` | application factory, lifespan, middleware order | Phase 2A |
| `app/core/` | config, logging, errors, security, rate limiter, metrics, DI container, time conventions | Phase 2A |
| `app/middleware/` | pure ASGI middleware (request context, body limit, timeout, rate limit) | Phase 2A |
| `app/db/`, `migrations/`, `alembic.ini` | engine, sessions, transactions, ORM base, migrations | Phase 2A (Phase 2B adds migrations) |
| `app/realtime/` | event envelope, event bus, WebSocket connection manager | Phase 2A |
| `app/api/` | routers, pagination | Phase 2A (Phase 2B keeps the routes) |
| `app/domains/` | service protocols, provisional contracts, placeholder services, registry | interfaces Phase 2A; implementations Phase 2B |
| `tests/` | backend tests | both |

The Phase 1 placeholder folders (`api/`, `routing/`, `analytics/`, `schemas/`, `services/`)
were replaced by this layout; their responsibilities map to `app/api`, `app/domains/routing.py`,
`app/domains/analytics.py`, the contracts in `app/domains/*`, and the service registry.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `ValidationError: invalid production configuration` at start | fix the listed settings (debug, CORS, admin token, database) |
| readiness 503 with `migrations: not_initialized` | run `alembic upgrade head` or set `TRANSITIQ_DB_AUTO_MIGRATE=true` |
| protected endpoint returns 401 `AUTH_NOT_CONFIGURED` | no token digests configured (fail closed); configure `TRANSITIQ_AUTH_TOKENS` |
| WebSocket closes with 1008 | the browser `Origin` is not in `TRANSITIQ_CORS_ORIGINS` |
| WebSocket closes with 1013 | `TRANSITIQ_WS_MAX_CONNECTIONS` reached |
| `[Errno 10048]` on start | the port is in use; choose another `--port` |
| domain endpoint returns 501 | expected: the Phase 2B service is not implemented |
| rate limits differ between workers | the limiter is per process (ADR-004); run one worker |
