# Deployment guide

How to run TransitIQ on one machine: for development, for a local or offline demonstration, or in Docker. **There is no public deployment.** Everything below runs on your own computer.

## 1. What runs

One Python process (FastAPI + uvicorn, a single worker) serves the API under `/api/v1`, the WebSocket at `/api/v1/ws`, and the built web application (`frontend/dist`) at `/`. A single worker is required because the rate limiter, event bus, WebSocket registry and job tables are kept in that process (`backend/docs/security_reliability_report.md`, section 6).

## 2. Requirements

| Item | Version | Needed for |
|---|---|---|
| Python | 3.12 (tested 3.12.10) | Backend, data pipeline |
| Node.js and npm | Node 24, npm 11 (Node 20+ should work) | Building the web application only |
| Docker | Tested with 29.8 | Optional container route |
| Disk | About 1 GB for the repository and local tables; 2.2 GB for the Docker image | |
| RAM | 2 GB free is enough for the server; simulations add load | |

## 3. Set up from a fresh clone

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt -r backend/requirements.txt
```

### Local-only data (not in Git)

Three V2.1 tables are too large for Git (about 360 MB): `datasets/synthetic/v2_1/historical_traffic.parquet`, `traffic_features.parquet` and `traffic_targets.parquet`. Rebuild them once (about 45–55 minutes):

```bash
python scripts/prepare_data.py --version v2.1 --seed 42
```

Their SHA-256 checksums are in `datasets/manifests/complete_dataset_manifest.json`. The server verifies them at startup and reports `verification: pass`. Everything else is committed: road network, facilities, scenarios, model artifacts (`models/`), experiment results, and the map context layer (`frontend/public/context-roads.geojson`).

### Web application

```bash
cd frontend
npm ci
npm run build          # type-check + production build into frontend/dist
```

## 4. Start: one command

```bash
python scripts/start_demo.py              # checks, then serves http://127.0.0.1:8900
python scripts/start_demo.py --build      # also (re)builds the web application
python scripts/start_demo.py --check      # checks only
python scripts/start_demo.py --port 8901  # another port
```

The script checks the Python packages, the built web app, the local tables and the port. If `backend/.env` is missing, it creates demonstration access tokens by running `scripts/demo_setup.py`. The tokens are stored as SHA-256 digests in `backend/.env`; the plain tokens for presenters go to `backend/var/demo_tokens.txt`. Both files are git-ignored. Never commit or share them.

Open http://127.0.0.1:8900. Read-only pages need no sign-in. To create incidents, run what-ifs, start comparisons or control the replay, choose **Operator sign-in** and paste the token for the role you need:

| Role | Can |
|---|---|
| `traffic_operator` | Create, edit and clear incidents; run diversion what-ifs |
| `emergency_operator` | Emergency route requests and E1–E3 comparisons |
| `admin` | Everything above, plus twin comparisons and replay control |

## 5. Development mode (hot reload)

Two terminals:

```bash
# 1. backend (from backend/)
../.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900
# 2. frontend (from frontend/)
npm run dev            # http://127.0.0.1:5173, proxies /api and the WebSocket to port 8900
```

## 6. Configuration

Settings are environment variables with the prefix `TRANSITIQ_`; `backend/.env` is read at startup. Main settings: `backend/app/core/config.py`.

| Variable | Default | Meaning |
|---|---|---|
| `TRANSITIQ_AUTH_TOKENS` | none (protected endpoints fail closed) | JSON list of `{name, role, sha256}` |
| `TRANSITIQ_DATABASE_URL` | `sqlite:///./var/transitiq.db` | Incidents, audit log |
| `TRANSITIQ_DB_AUTO_MIGRATE` | false | Apply database migrations at startup (the demo setup sets it to true) |
| `TRANSITIQ_RATE_LIMIT_REQUESTS` | 120 per 60 s per client | The demo setup uses 600 |
| `TRANSITIQ_SERVE_FRONTEND` | true | Serve `frontend/dist` from the same process |
| `TRANSITIQ_FRONTEND_DIST` | `frontend/dist` | Alternative build folder |
| `TRANSITIQ_CORS_ORIGINS` | the Vite dev origins | Extra origins allowed for the API and WebSocket. Same-origin pages are always allowed. |
| `TRANSITIQ_REPLAY_SPEED` | 1.0 | Replay speed (1 = real time; 5 simulated minutes per 5 minutes) |

Database migrations: with `TRANSITIQ_DB_AUTO_MIGRATE=true` the server applies them at startup. Otherwise run `alembic upgrade head` from `backend/`. Readiness (`/api/v1/health/ready`) reports the migration state.

## 7. Docker

Build from the repository root. The image builds the web application in a Node stage and copies only the static files into the Python runtime image:

```bash
docker build -t transitiq:release .
docker run --rm -p 127.0.0.1:8900:8900 \
  -e TRANSITIQ_AUTH_TOKENS='[{"name":"admin-1","role":"admin","sha256":"<sha256 of your token>"}]' \
  -e TRANSITIQ_DB_AUTO_MIGRATE=true \
  -v transitiq-var:/app/backend/var \
  -v "$PWD/datasets/synthetic/v2_1/historical_traffic.parquet:/app/datasets/synthetic/v2_1/historical_traffic.parquet:ro" \
  -v "$PWD/datasets/synthetic/v2_1/traffic_features.parquet:/app/datasets/synthetic/v2_1/traffic_features.parquet:ro" \
  -v "$PWD/datasets/synthetic/v2_1/traffic_targets.parquet:/app/datasets/synthetic/v2_1/traffic_targets.parquet:ro" \
  transitiq:release
```

To compute a token digest: `python -c "import hashlib,sys;print(hashlib.sha256(sys.argv[1].encode()).hexdigest())" <token>`.

**Verification record (25 December 2026, final release code, image `sha256:9d53b8d4a5af`, 2.13 GB, Docker 29.8.0):**

* The container became healthy about 15 s after start and runs as the non-root user `transitiq`.
* `/api/v1/health/ready`: ready; database ok; migrations 0002, up to date.
* All 15 services were reported `available`.
* `/` and deep links (`/twin`, `/emergency`) returned the web app.
* `/api/v1/system/session` with a throwaway admin token returned role `admin`; a protected POST without a token returned 401.
* Stored hardening results were served.
* The full end-to-end suite passed against the container: 21 passed, 1 skipped (desktop and Pixel 7; the skip-link check does not apply on phones).
* The container, its volume and the throwaway token were removed afterwards.

An earlier image (`sha256:568256c409fc`, commit `8c39f8a`) passed the same checks with the desktop suite.

## 8. Health checks

| URL | Use |
|---|---|
| `/api/v1/health/live` | The process is up (Docker `HEALTHCHECK`) |
| `/api/v1/health/ready` | Database, migrations, datasets and services |
| `/api/v1/system/services` | Status of each of the 15 services |
| `/api/v1/system/session` | Who the current token belongs to (never echoes the token) |

## 9. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `start_demo.py` reports missing traffic tables | Rebuild them (section 3) or copy them from a machine that has them; checksums must match |
| "Server unreachable" banner in the web app | The backend stopped. Restart `python scripts/start_demo.py`; the page recovers on its own |
| "Live updates off" pill | WebSocket blocked or the backend restarting. Pages fall back to polling every 30 s |
| Map background is plain | OSM tiles need internet. The bundled street layer and all traffic layers still work; the layers button switches the background |
| Operator actions say "Sign-in needed" | Paste a token from `backend/var/demo_tokens.txt`. "Not permitted for your role" means a different role is needed |
| "Server is busy" | Rate limit or a full what-if queue (4 jobs). Wait the number of seconds shown |
| A what-if or comparison is slow | The first simulation after a restart builds the network path set (about 20–40 s), then runs about a minute. Other requests slow down while it runs (`backend/docs/performance_investigation.md`) |
| Port in use | `python scripts/start_demo.py --port 8901` |
| WebSocket 403 from another origin | Add that origin to `TRANSITIQ_CORS_ORIGINS` |
