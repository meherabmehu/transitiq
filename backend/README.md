# TransitIQ backend (Phase 2B)

Modular-monolith FastAPI application (one process; see `docs/architecture.md`). Phase 2A
built the infrastructure; Phase 2B adds the data-backed domain services on the canonical
synthetic V2.1 dataset: turn-aware routing (strategies A–F), coordination, prediction,
alerts, incidents, emergency routing (E1–E3), diversion impact, the digital twin, demand and
analytics, and the measured evaluation results.

| Category | Contents |
|---|---|
| Infrastructure (Phase 2A) | health/readiness, configuration and production validation, error envelope, request ids, timing, body limit, timeout, rate limit, security headers, CORS, bearer-token roles, structured logs with redaction, request metrics, admin audit log, Alembic migrations, WebSocket manager and event bus |
| Data-backed services (Phase 2B) | road network and GeoJSON, replayed traffic state with missing-data fallback, predictions with intervals, alerts, routes / alternatives / compare / validate / reroute, assignment ledger, optimization plans, diversion-impact jobs, incidents, emergency E1–E3, scenarios and digital twin, demand, analytics, evaluation results |
| Real time | first-message WebSocket auth, role-based channels, replay broadcaster (`traffic.updated`, `alerts.updated`, `network_health.updated`), incident, closure and simulation events |
| Not implemented | asynchronous experiments over HTTP (`POST /experiments` answers 501: experiments run from the CLI in `experiments/phase2b/`) |

Every data-backed response is labelled `synthetic: true` with its `dataset_version` and
`time_basis`; nothing is a Dhaka measurement. Without the dataset registry (or with
`TRANSITIQ_DATA_SERVICES_ENABLED=false`) the data-backed domains fall back to HTTP 501 as in Phase 2A.

Documentation: [docs/api_conventions.md](docs/api_conventions.md),
[docs/api_feature_mapping.md](docs/api_feature_mapping.md),
[docs/architecture_decisions.md](docs/architecture_decisions.md),
[docs/security_reliability_report.md](docs/security_reliability_report.md),
[docs/simulation_service.md](docs/simulation_service.md),
[docs/storage_benchmark.md](docs/storage_benchmark.md),
the frontend guide [../docs/frontend_integration/README.md](../docs/frontend_integration/README.md)
and the routing report [../docs/routing_engine_report.md](../docs/routing_engine_report.md).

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
| `TRANSITIQ_DATA_SERVICES_ENABLED` | `true` | build the data-backed services at startup |
| `TRANSITIQ_DATASET_VERSION` | registry default (`v2.1`) | dataset from `datasets/dataset_registry.json` |
| `TRANSITIQ_REPLAY_START` / `_SPEED` | `2026-09-28T08:00:00+06:00` / `1.0` | replay clock over the 30-day synthetic history; speed 0 freezes it |
| `TRANSITIQ_DATASET_VERIFY_CHECKSUMS` | `true` | verify committed dataset files against the manifest at startup |
| `TRANSITIQ_WS_BROADCAST_ENABLED` | `true` | push traffic / alerts / network health on each replay interval |
| `TRANSITIQ_WS_*`, `TRANSITIQ_SIM_*` | see `app/realtime/settings.py`, `docs/simulation_service.md` | WebSocket limits and timeouts; digital-twin runs directory and pacing |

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

Tables: `admin_audit_log` (0001) and `incidents` (0002, operator incidents and closures).

## Run

```powershell
# once, from the repository root: rebuild the local-only parquet files (gitignored)
../.venv/Scripts/python.exe scripts/prepare_data.py --version v2.1 --seed 42
# from backend/
../.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900 --no-access-log
```

Start-up builds the dataset context, turn-aware graph and services in 2–4 s; the digital
twin builds its network on first use (about 25 s on an idle machine). Check
`GET /api/v1/system/services` for which domains are real.

`--no-access-log` because the application writes its own structured access log with
request ids. Endpoints:

* Liveness: `GET /api/v1/health/live` (alias `GET /api/health`)
* Readiness: `GET /api/v1/health/ready` (503 until migrations are applied)
* OpenAPI: `/api/v1/openapi.json`, Swagger UI `/api/v1/docs`, ReDoc `/api/v1/redoc` (disabled in production unless `TRANSITIQ_DOCS_ENABLED=true`)
* WebSocket: `ws://127.0.0.1:8900/api/v1/ws` (authenticate with a first `{"type":"auth","token":…}` message; see the frontend guide)

## Tests

```powershell
../.venv/Scripts/python.exe -m pytest                       # from backend/ (about 5 min)
../.venv/Scripts/python.exe scripts/load_test.py            # API load test, writes docs/results/load_test.json
../.venv/Scripts/python.exe scripts/routing_audit.py        # legality / alternatives audit
../.venv/Scripts/python.exe scripts/export_contracts.py     # OpenAPI + real examples for the frontend
../.venv/Scripts/python.exe -m app.data.validation --full   # dataset integrity
```

Tests use temporary SQLite files and random per-run tokens. Tests that need the local-only
parquet files skip cleanly when they are absent; the Phase 2A contract tests run without
any dataset.

## Package layout and ownership

| Path | Responsibility | Owner |
|---|---|---|
| `app/main.py` | application factory, lifespan, middleware order | Phase 2A |
| `app/core/` | config, logging, errors, security, rate limiter, metrics, DI container, time conventions | Phase 2A |
| `app/middleware/` | pure ASGI middleware (request context, body limit, timeout, rate limit) | Phase 2A |
| `app/db/`, `migrations/`, `alembic.ini` | engine, sessions, transactions, ORM base, migrations | Phase 2A (Phase 2B adds migrations) |
| `app/realtime/` | event envelope, event bus, WebSocket manager, auth protocol, channel permissions, publisher, replay broadcaster | Phase 2A, 2B |
| `app/data/` | dataset context (registry, manifest, replay clock, cached reads) and integrity validation | Phase 2B |
| `app/routing/` | turn-aware routing graph (movement table, snapping, Dijkstra, Yen, validation) | Phase 2B |
| `app/intelligence/` | edge cost model and strategies A–F shared with the experiments | Phase 2B |
| `app/services/` | service implementations and `runtime.py` (builds and registers them) | Phase 2B |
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
| domain endpoint returns 501 | the dataset registry is missing or `TRANSITIQ_DATA_SERVICES_ENABLED=false`; `GET /system/services` shows why |
| 503 `DATASET_UNAVAILABLE` | a local-only parquet file is missing: run `scripts/prepare_data.py --version v2.1 --seed 42` |
| WebSocket closes with 4401 / 4408 | invalid token / no auth message within 5 s or idle timeout |
| rate limits differ between workers | the limiter is per process (ADR-004); run one worker |
