<div align="center">

# TransitIQ

**Predictive, coordinated traffic decision support for Dhaka**

Forecasts congestion, recommends routes that don't just move the jam onto the next road, tests a diversion on the whole network before anyone uses it, and compares strategies in a paired digital twin.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![XGBoost](https://img.shields.io/badge/XGBoost-forecasting-EB5E28)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/tests-367%20backend%20%7C%2081%20repo%20%7C%2015%20unit%20%7C%2021%20e2e-2E7D32)

*YSSE Innovation 1.0 (Inter-Wing Hackathon 2026) · Problem 05: Smart Mobility · study area: central Dhaka, Bangladesh*

![TransitIQ Command Center](docs/screenshots/desktop/01-command-center.png)

</div>

> [!IMPORTANT]
> **Data disclosure.** The road network, hospitals, signals and turn restrictions are **real** OpenStreetMap data. **All traffic data (speeds, flows, queues, incidents) is synthetic**: our own simulator produces it, calibrated against DhaTraX, the only openly licensed real Dhaka traffic measurements we found. Every result in this repository is a simulation result. There is no public deployment.

---

## Contents

1. [Overview](#1-overview)
2. [Key features](#2-key-features)
3. [System architecture](#3-system-architecture)
4. [AI and optimisation pipeline](#4-ai-and-optimisation-pipeline)
5. [Data foundation](#5-data-foundation)
6. [Technology stack](#6-technology-stack)
7. [Repository structure](#7-repository-structure)
8. [Getting started](#8-getting-started)
9. [Configuration](#9-configuration)
10. [Authentication, roles and credentials](#10-authentication-roles-and-credentials)
11. [API reference](#11-api-reference)
12. [Testing and quality](#12-testing-and-quality)
13. [Results](#13-results)
14. [Limitations](#14-limitations)
15. [Documentation index](#15-documentation-index)
16. [Licensing and attribution](#16-licensing-and-attribution)

---

## 1. Overview

### The problem

Navigation apps optimise each trip on its own. When thousands of drivers get the same "best" detour, the detour fills up and the jam moves (in theory terms: user equilibrium, not the system optimum; at worst, Braess's paradox). Dhaka adds a second problem: there is almost no open, machine-readable traffic data. No open speed history, loop-detector feed or origin–destination matrix exists for the study area.

### The approach

TransitIQ doesn't claim a new algorithm. It combines established methods into one decision-support tool for a city with little data, and measures where each part helps and where it doesn't:

| Pillar | What it does |
|---|---|
| **Forecast** | Speed and congestion 5, 15 and 30 minutes ahead on every simulated road, each with a calibrated likely range and a reliability label |
| **Coordinate fairly** | Route recommendations count the load of routes already recommended (marginal-cost incremental assignment). There's a hard cap: no driver is sent more than 15 % longer than their own fastest option |
| **Check before diverting** | Two identical simulations, with and without the diversion, show the effect on every road before an operator acts |
| **Test in a twin** | Today's routing against TransitIQ, on the same snapshot, demand, incidents, signals and seed, so the strategy is the only difference |

**Research question:** can coordinated predictive route recommendations reduce total network travel time while limiting the extra travel time for each traveller? Five sub-questions (Q1–Q5) and six hypotheses (H1–H6) are answered in [docs/research/research_questions_q1_q5.md](docs/research/research_questions_q1_q5.md).

## 2. Key features

| Page | Route | Answers |
|---|---|---|
| Command Center | `/` | What is the network like now, and what needs attention? |
| Traffic Forecast | `/forecast` | Where will congestion be in 5, 15 or 30 minutes, and how sure is that? |
| Incidents | `/incidents` | What is blocking the network? Record accidents, works and closures; routing and alerts react immediately |
| Route Planner | `/routes` | Which route should this trip take: *Fastest*, *Balanced* or *Cooperative* (15 % fairness cap)? |
| Emergency Response | `/emergency` | Which hospital can this vehicle reach fastest by road, and what does simulated signal priority gain and cost? |
| Network Impact Lab | `/impact` | If we divert traffic around an incident, what happens to the rest of the network? |
| Digital Twin | `/twin` | Would TransitIQ have made this morning better than today's routing? |
| Analytics & Research | `/research` | The evidence, the answers to Q1–Q5, negative results and limits, with CSV downloads |

Every page opens with a one-sentence plain-language answer. Every number carries a provenance tag (*Synthetic data*, *Simulation*, *Forecast*, *Real map data (OSM)*, *Recorded experiment*), and every page has a "How to read this page" panel. The interface works on desktop, tablet and phone, and runs fully offline with a bundled street layer.

<details>
<summary><b>Screenshots</b> (click to expand)</summary>

| | |
|---|---|
| ![Forecast](docs/screenshots/desktop/02-traffic-forecast.png) | ![Route Planner](docs/screenshots/desktop/04-route-planner.png) |
| ![Emergency](docs/screenshots/desktop/05-emergency.png) | ![Network Impact Lab](docs/screenshots/desktop/06-network-impact-lab.png) |
| ![Digital Twin](docs/screenshots/desktop/07-digital-twin.png) | ![Analytics & Research](docs/screenshots/desktop/08-analytics-research.png) |

All sizes (desktop, tablet, phone): [docs/screenshots/](docs/screenshots/)
</details>

## 3. System architecture

### 3.1 High-level view

A single FastAPI process serves the REST API, the WebSocket and the built React application. Everything runs on one laptop without internet.

```mermaid
flowchart LR
    subgraph DATA["Data foundation (offline, versioned)"]
        OSM["OpenStreetMap<br/>road network, hospitals,<br/>signals, turn rules (real)"]
        DTX["DhaTraX + Open-Meteo<br/>(real, calibration and<br/>scenario inputs only)"]
        GEN["Synthetic traffic generator<br/>V2.1 queue model<br/>30 days x 517 roads x 5 min"]
        MOD["Trained models<br/>XGBoost 5/15/30 min,<br/>onset classifier, conformal ranges"]
        EXP["Recorded experiments<br/>strategies A-F, diversion,<br/>emergency, robustness"]
        OSM --> GEN
        DTX --> GEN
        GEN --> MOD
        GEN --> EXP
    end

    subgraph BACKEND["Backend (FastAPI, one process)"]
        API["REST API /api/v1<br/>78 endpoints"]
        WS["WebSocket /api/v1/ws<br/>live updates"]
        SVC["15 domain services"]
        SEC["Security middleware<br/>tokens, roles, rate limits,<br/>timeouts, CSP, audit log"]
        DB[("SQLite + Alembic<br/>incidents, audit,<br/>twin comparisons")]
        SEC --> API
        API --> SVC
        WS --> SVC
        SVC --> DB
    end

    subgraph FRONTEND["Web app (React 19 + TypeScript)"]
        UI["8 pages<br/>MapLibre GL map,<br/>Recharts, TanStack Query"]
    end

    DATA --> SVC
    UI -- "HTTPS JSON" --> SEC
    UI <-- "push events" --> WS
    USER(("Operator /<br/>planner")) --> UI
```

### 3.2 Backend layers

```mermaid
flowchart TB
    R["api/routes<br/>HTTP + WebSocket endpoints, request validation (Pydantic)"]
    M["middleware + core/security<br/>token auth, role checks, rate limiting, body-size limit, timeouts, security headers"]
    S["services<br/>traffic, prediction, alerts, routing, incidents, emergency,<br/>simulation, twin_compare, impact, analytics, network, state, runtime"]
    D["domains / routing / intelligence<br/>routing strategies A-F, path search, fairness cap,<br/>forecasting, drift monitor, fallback chain"]
    DA["data + db<br/>dataset loaders (Parquet, GeoJSON), SQLAlchemy models, Alembic migrations"]
    RT["realtime<br/>replay clock, channel broadcasting"]
    R --> M --> S --> D --> DA
    S --> RT
```

### 3.3 Request flow: planning a route

```mermaid
sequenceDiagram
    autonumber
    participant U as Route Planner (browser)
    participant A as FastAPI /api/v1/routes
    participant RS as Routing service
    participant P as Prediction service (XGBoost)
    participant L as Assignment ledger
    U->>A: POST origin, destination, preference
    A->>RS: validate request (rate limit, schema)
    RS->>RS: k diverse legal candidates on the turn-aware graph<br/>(no prohibited turns, no closed roads)
    RS->>P: predicted travel time per road at departure time
    P-->>RS: speeds + conformal ranges + reliability
    alt Balanced / Cooperative
        RS->>L: load of earlier recommendations
        L-->>RS: anticipated volumes
        RS->>RS: marginal cost with BPR delay curve
    end
    RS->>RS: Cooperative: keep routes within +15 % of fastest
    RS-->>A: up to 3 routes, time range, warnings
    A-->>U: JSON response (provenance-tagged)
```

### 3.4 Replay clock and live updates

There is no live traffic feed for Dhaka, so TransitIQ **replays** its 30 simulated days as if they were happening now. The replay time in the top bar (for example *28 Sept, 08:00*) is the time inside that history. Administrators can jump to the morning peak, midday, the evening peak or night, and run at ×1, ×12 or ×60. All pages follow one clock, and the server pushes traffic, alert and incident events to every open page over the WebSocket. The token travels in the first message, never in the URL.

## 4. AI and optimisation pipeline

```mermaid
flowchart LR
    O["Observe<br/>latest speeds, lags,<br/>neighbours, incidents,<br/>rain, calendar"] --> C{"Inputs OK?<br/>missing / stale /<br/>drift detected"}
    C -- yes --> X["XGBoost<br/>one model per horizon<br/>5 / 15 / 30 min"]
    C -- no --> F["Fallback chain<br/>same-slot history -><br/>recent observation -> none"]
    X --> Q["Split-conformal<br/>90 % likely range"]
    F --> Q
    Q --> LB["Reliability label<br/>high / medium / low<br/>+ degraded flag"]
    LB --> USE["Map colours, alerts,<br/>route travel times"]
    X --> HGB["Onset classifier (HGB)<br/>congestion within 15 min"] --> AL["Alerts"]
```

| Component | Method | Used by |
|---|---|---|
| Speed forecasting | XGBoost regression per horizon: 400 trees, depth 8, absolute-error loss. Chosen over ridge regression and histogram gradient boosting on validation error | Forecast, Command Center, Route Planner |
| Uncertainty | Split-conformal 90 % intervals per horizon and speed-ratio group | Likely ranges on forecasts and routes |
| Congestion onset | Histogram gradient-boosting classifier | Alerts |
| Trust controls | Fallback chain, degraded and reliability flags, drift monitor over the last 6 intervals | Reliability panel, conservative routing |
| Coordinated, fair routing | Marginal-cost incremental assignment, hard 15 % detour cap | Route Planner, Digital Twin |
| Adaptive diversion | Re-assess every 15 min; divert 0–50 % only if predicted vehicle-hours are saved | Network Impact Lab |

**Leakage control.** Only 28 operational features (ones a real deployment could observe) are allowed into the product model, and a guard blocks simulator-only state. Data are split chronologically: train days 1–21, validation 22–25, test 26–30, with 30-minute gaps. The test set is scored once.

**Routing strategies compared:** A shortest distance · B fastest now · C fastest predicted · D marginal cost, no prediction · E predicted marginal cost · F = E + fairness cap (TransitIQ). The Route Planner maps *Fastest* to C, *Balanced* to E and *Cooperative* to F.

## 5. Data foundation

| Dataset | Source and licence | Content |
|---|---|---|
| Road network | OpenStreetMap via OSMnx (ODbL) | 6,267 nodes, 14,981 directed edges; simulation subnetwork of 517 segments (53.97 km) |
| Facilities, signals, rules | OpenStreetMap (ODbL) | 250 hospitals, 95 emergency facilities, 79 signal nodes, 25 turn restrictions, 499 road rules |
| DhaTraX v1.0 | Zenodo [10.5281/zenodo.22157752](https://doi.org/10.5281/zenodo.22157752) (CC BY 4.0) | Real camera-derived speed and flow at 3 signalised approaches. **Calibration only** |
| Weather | Open-Meteo (CC BY 4.0) | 4,392 hourly rain and temperature records. Informs scenario distributions only |
| **Synthetic traffic V2.1** | Generated by this repository | 4,466,880 rows (30 days × 517 roads × 288 intervals), features, targets, OD demand, incidents, 20 scenarios |

83 dataset files (1,031 MB) are registered with version, size, SHA-256, source and licence in [datasets/manifests/complete_dataset_manifest.json](datasets/manifests/complete_dataset_manifest.json). The three large V2.1 tables (about 360 MB) aren't in Git. They are rebuilt with one command and checked against their checksums at startup. Details: [docs/dataset_sources.md](docs/dataset_sources.md) · [docs/data_dictionary.md](docs/data_dictionary.md) · [docs/final_dataset_inventory.md](docs/final_dataset_inventory.md).

## 6. Technology stack

All free and open source. No paid services, API keys or commercial traffic APIs are used.

| Layer | Technologies |
|---|---|
| Data and ML | Python 3.12, OSMnx, NetworkX, GeoPandas, Shapely, pandas, NumPy, SciPy, PyArrow, scikit-learn, XGBoost |
| Backend | FastAPI, Starlette, Pydantic, Uvicorn, websockets, SQLAlchemy, Alembic, SQLite |
| Frontend | React 19, TypeScript (strict), Vite 7, Tailwind CSS 4, TanStack Query, React Router, MapLibre GL JS 5, Recharts |
| Quality | pytest, Vitest + Testing Library, Playwright (Microsoft Edge), ESLint |
| Delivery | One-command start script; multi-stage Docker image (Node build stage + Python runtime, non-root user) |

## 7. Repository structure

```text
transitiq/
├── backend/                 FastAPI application
│   ├── app/
│   │   ├── api/routes/      REST + WebSocket endpoints
│   │   ├── core/            settings, token security and roles, rate limiting, errors, metrics
│   │   ├── middleware/      body-size limits, timeouts, request context, security headers
│   │   ├── services/        15 domain services (traffic, prediction, routing, twin, ...)
│   │   ├── routing/         path search, strategies A-F, fairness cap
│   │   ├── intelligence/    forecasting runtime, drift monitor, fallbacks
│   │   ├── realtime/        replay clock and WebSocket channels
│   │   ├── data/ db/        dataset loaders, SQLAlchemy models
│   │   └── main.py          application factory
│   ├── migrations/          Alembic migrations
│   ├── tests/               backend test suite (367 tests)
│   └── docs/                backend design, security, performance notes
├── frontend/                React + TypeScript web app
│   ├── src/pages/           the eight pages
│   ├── src/map/             MapLibre map, offline street layer
│   ├── src/api/             typed API client + WebSocket
│   └── e2e/                 Playwright end-to-end tests
├── simulation/              dynamic queue simulator
├── ml/                      feature building, training, evaluation
├── models/prediction/       trained models + metadata (pred-v2.1)
├── experiments/             experiment code and recorded results
├── scripts/                 data pipeline, validation, demo start-up
├── datasets/                raw, processed and synthetic data + manifests
├── config/                  data pipeline configuration (YAML)
├── tests/                   repository data and integrity tests (81 tests)
├── docs/                    research, architecture, guides, audits, screenshots
├── Dockerfile               multi-stage production image
└── requirements*.txt        Python dependencies (pinned lock file included)
```

## 8. Getting started

### Prerequisites

* Python **3.12** (tested with 3.12.10)
* Node.js **20+** (only to build the web app; tested with Node 24)
* About 4 GB of free RAM and 2 GB of disk for the data
* Optional: Docker 24+

### 8.1 Local install

```bash
git clone https://github.com/meherabmehu/transitiq.git
cd transitiq
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt -r backend/requirements.txt
```

### 8.2 Rebuild the local-only traffic tables (once)

```bash
python scripts/prepare_data.py --version v2.1 --seed 42     # about 45-55 min; deterministic, checksum-verified
```

### 8.3 Run

```bash
python scripts/start_demo.py --check     # checks Python, packages, build, datasets and .env
python scripts/start_demo.py --build     # builds the web app (Node.js), then serves it
```

Open **http://127.0.0.1:8900**. Read-only pages need no sign-in. Interactive API docs: http://127.0.0.1:8900/api/v1/docs.

### 8.4 Development mode (hot reload)

```bash
# terminal 1 (from backend/)
../.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8900
# terminal 2 (from frontend/)
npm install && npm run dev               # http://127.0.0.1:5173, proxies /api and the WebSocket
```

### 8.5 Docker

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

The image runs as a non-root user and becomes healthy in about 15 s. Full guide, including troubleshooting: [docs/deployment_guide.md](docs/deployment_guide.md).

## 9. Configuration

Settings are environment variables with the prefix `TRANSITIQ_`, read from the environment or `backend/.env` at startup (see [backend/app/core/config.py](backend/app/core/config.py)).

| Variable | Default | Meaning |
|---|---|---|
| `TRANSITIQ_AUTH_TOKENS` | none: protected endpoints fail closed | JSON list of `{name, role, sha256}` |
| `TRANSITIQ_DATABASE_URL` | `sqlite:///./var/transitiq.db` | Incidents, audit log, twin comparisons |
| `TRANSITIQ_DB_AUTO_MIGRATE` | `false` | Apply Alembic migrations at startup |
| `TRANSITIQ_RATE_LIMIT_REQUESTS` | 120 per 60 s per client | Request rate limit (the demo setup uses 600) |
| `TRANSITIQ_SERVE_FRONTEND` | `true` | Serve `frontend/dist` from the same process |
| `TRANSITIQ_FRONTEND_DIST` | `frontend/dist` | Alternative web-app build folder |
| `TRANSITIQ_CORS_ORIGINS` | Vite dev origins | Extra allowed origins (same-origin is always allowed) |
| `TRANSITIQ_REPLAY_SPEED` | `1.0` | Replay speed (1 = real time) |

Readiness (`/api/v1/health/ready`) reports dataset, model and migration state.

## 10. Authentication, roles and credentials

> [!NOTE]
> **No credentials are stored in this repository, by design.** There are no default passwords and no shared demo tokens. Protected endpoints refuse every request until you configure your own tokens.

* **Visitors** (no sign-in) can view every page, forecast, route and stored result.
* **Operators** sign in with a bearer token through *Operator sign-in* in the top bar.

| Role | Permissions |
|---|---|
| `traffic_operator` | Create, edit and clear incidents; run diversion what-ifs |
| `emergency_operator` | Emergency route requests and E1–E3 comparisons |
| `admin` | Everything above, plus digital-twin comparisons and replay control |

**Getting credentials for a local demo.** On first start, `python scripts/start_demo.py` runs `scripts/demo_setup.py`. That script generates one random token per role and handles it like this:

* the server keeps only **SHA-256 digests**, in `backend/.env`
* the plain tokens go to `backend/var/demo_tokens.txt`, for the presenter

Both files are git-ignored and machine-local. Paste the token for the role you need into *Operator sign-in*. To make your own token for Docker or another deployment:

```bash
python -c "import hashlib,sys;print(hashlib.sha256(sys.argv[1].encode()).hexdigest())" "<your-token>"
```

**Security controls:**

* tokens are compared in constant time and never echoed back (`/api/v1/system/session` returns only the name and role)
* role checks on every protected endpoint
* per-client rate limits on HTTP and WebSocket
* request body-size limits and timeouts
* Content-Security-Policy and security headers
* an audit log for every change

Known gaps: tokens don't expire; one process; SQLite. Details: [backend/docs/security_reliability_report.md](backend/docs/security_reliability_report.md).

## 11. API reference

Base path `/api/v1`, 78 endpoints. The OpenAPI contract is in [docs/frontend_integration/openapi.json](docs/frontend_integration/openapi.json), with example responses in [docs/frontend_integration/examples/](docs/frontend_integration/examples/).

| Group | Example endpoints | Access |
|---|---|---|
| Health and system | `GET /health/live`, `GET /health/ready`, `GET /system/session`, `GET /system/services` | Public |
| Network | `GET /network`, `GET /network/roads/{id}`, `GET /network/signals`, `GET /network/restrictions` | Public |
| Traffic and replay | `GET /traffic`, `GET /traffic/summary`, `GET /traffic/roads/{id}/history`, `POST /traffic/replay` | Replay control: admin |
| Predictions and alerts | `GET /predictions`, `GET /alerts`, `POST /alerts/{id}/acknowledge` | Public / operator |
| Routing | `POST /routes`, `POST /routes/alternatives`, `POST /routes/compare`, `POST /routes/reroute` | Public |
| Incidents | `GET/POST /incidents`, `PATCH/DELETE /incidents/{id}` | Writes: traffic operator |
| Emergency | `GET /emergency/facilities`, `POST /emergency/requests` | Requests: emergency operator |
| Network impact | `POST /impact/diversions`, `GET /impact/diversions/{job_id}` | What-ifs: traffic operator |
| Digital twin | `POST /twin/comparisons`, `GET /twin/comparisons/{id}/timeseries` | Runs: admin |
| Analytics and evaluation | `GET /analytics/bottlenecks`, `GET /analytics/export/{name}.csv`, `GET /evaluation/results` | Public |
| Simulation, demand, scenarios | `GET /simulation/status`, `GET /demand/od-matrix`, `GET /scenarios` | Control: admin |
| Realtime | `WS /ws`, `WS /ws/{channel}` | Public read; token in first message |

## 12. Testing and quality

```bash
python -m pytest -q tests                                  # repository data and integrity tests
cd backend && ../.venv/Scripts/python.exe -m pytest -q     # backend: API, routing, prediction, twin, security
python scripts/validate_datasets.py --version v2.1         # 47 dataset checks
cd frontend && npm run lint && npm test && npm run build   # lint, unit tests, production build
E2E_BROWSER_CHANNEL=msedge npm run e2e                     # end-to-end against the running app
```

| Suite | Result on the final code |
|---|---|
| Backend (pytest) | 367 passed |
| Repository data and integrity | 81 passed |
| Frontend unit (Vitest) | 15 passed; lint clean; strict type check and build pass |
| End-to-end (Playwright, desktop + Pixel 7) against the Docker image | 21 passed, 1 skipped (skip-link check does not apply on phones) |
| Docker image | Healthy in about 15 s, non-root, 15 of 15 services available, auth enforced |

## 13. Results

All figures are simulation results on synthetic data.

| Question | Result | Evidence |
|---|---|---|
| Do individually shortest routes hurt the network? (Q1) | Yes: total travel time +15 % when every driver takes the shortest route; +5.9 % at half adoption | 3–5 seeds |
| Does TransitIQ beat today's routing? | Yes: strategy F, all drivers following, −287 veh·h (−6.4 %); better in all 10 extra scenarios | 3–5 seeds; scenarios 1 seed |
| Is coordination better than plain fastest-time routing? | **Not significantly**: B, C, E and F overlap within their 95 % confidence intervals | Negative result, reported |
| Do diversions help? (Q3) | Usually not: 22 of 70 helped. Assess-before-diverting was never worse (4 better, 6 unchanged, 0 worse over 10 roads) | 1 seed |
| How good is the forecast? | 15-min MAE 0.81 km/h vs 0.86 for the best baseline; 90 % range covers 90.4 %. Onset F1 0.661 vs 0.063 for persistence | Held-out synthetic days; optimistic |
| Does the fairness cap hold? (H2) | Predicted cap always holds; realised detour exceeds 15 % for about 1.8 % of drivers (forecast error) | Supported |
| What does emergency signal priority do? | Median trip 55.5 s faster, +65.3 veh·h for other traffic, over the 42 requests all methods reached | 1 seed, simulated priority |
| Can it scale? | Not shown: 16.3 requests/s at 50 clients, 8.4 at 100 on one laptop | Negative result, investigated |

Full analysis: [docs/research/research_questions_q1_q5.md](docs/research/research_questions_q1_q5.md) · [docs/network_optimization_report.md](docs/network_optimization_report.md) · [docs/ml/prediction_model_report.md](docs/ml/prediction_model_report.md) · [docs/final_project_completion_report.md](docs/final_project_completion_report.md).

## 14. Limitations

* **All traffic is synthetic.** There is no independent real-world test set. Simulated flow is about 15 % of real counts at the comparable sites, and the daytime peak is weak.
* **Forecast accuracy is optimistic.** With day-to-day signal-timing jitter, the 15-min error rises to 1.39 km/h and range coverage falls to 74 %.
* **Small seed counts.** 3–5 per strategy; the diversion study and scenario coverage used one seed.
* **Model scope.** Aggregate queue model, stable up to about 0.55 of the original demand; assumed signal timings; no per-vehicle-class modelling.
* **Simulated control.** Signal priority is simulated; TransitIQ doesn't control real signals.
* **Scale not demonstrated.** One process, SQLite, tokens don't expire.

Full list: [docs/dataset_limitations.md](docs/dataset_limitations.md).

## 15. Documentation index

| Topic | Documents |
|---|---|
| Final status | [Completion report](docs/final_project_completion_report.md) · [Requirements traceability](docs/requirements_traceability.md) · [Competition compliance](docs/competition_compliance.md) |
| Using and running | [User and operator guide](docs/user_guide.md) · [Deployment guide](docs/deployment_guide.md) · [Offline demonstration guide](docs/offline_demo_guide.md) · [Reproducibility](docs/reproducibility.md) |
| Research | [Research and literature](docs/research.md) · [Q1–Q5 answers](docs/research/research_questions_q1_q5.md) · [Scientific evaluation](docs/research/phase2b_scientific_evaluation.md) · [Evaluation design](docs/evaluation.md) · [Final research review](docs/research/final_research_review.md) |
| Architecture and algorithms | [Architecture](docs/architecture.md) · [Algorithms](docs/algorithms.md) · [Routing engine](docs/routing_engine_report.md) · [Network optimisation](docs/network_optimization_report.md) · [Emergency intelligence](docs/emergency_intelligence_report.md) · [Backend architecture decisions](backend/docs/architecture_decisions.md) |
| AI / ML | [Prediction model report](docs/ml/prediction_model_report.md) · [Feature inventory](docs/ml/feature_inventory.md) · [Robustness](docs/ml/issue13_robustness_report.md) · [Leakage audit](docs/audits/feature_leakage_audit.md) |
| Data | [Sources](docs/dataset_sources.md) · [Data dictionary](docs/data_dictionary.md) · [Methodology](docs/dataset_methodology.md) · [Calibration](docs/final_calibration_report.md) · [Inventory](docs/final_dataset_inventory.md) · [Scenario catalogue](docs/scenario_catalog.md) · [Audits](docs/audits/) |
| Backend and API | [Backend README](backend/README.md) · [API conventions](backend/docs/api_conventions.md) · [Security and reliability](backend/docs/security_reliability_report.md) · [Performance investigation](backend/docs/performance_investigation.md) · [Frontend integration](docs/frontend_integration/README.md) |

## 16. Licensing and attribution

* Map data © OpenStreetMap contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright). Processed road files are a derived database under ODbL.
* DhaTraX by A. Protim Roy and A. Enam (2026), CC BY 4.0.
* Weather data by [Open-Meteo.com](https://open-meteo.com/), CC BY 4.0.
* Third-party library licences and the AI-assistance disclosure: [docs/competition_compliance.md](docs/competition_compliance.md).
