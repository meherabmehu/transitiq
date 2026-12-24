# TransitIQ: FastAPI backend (uvicorn, single worker) serving the built React frontend.
# Build from the REPOSITORY ROOT:
#
#   docker build -t transitiq-backend .
#   docker run --rm -p 8900:8900 \
#     -e TRANSITIQ_AUTH_TOKENS='[{"name":"admin-1","role":"admin","sha256":"<digest>"}]' \
#     -v transitiq-var:/app/backend/var \
#     -v "$PWD/datasets/synthetic/v2_1/historical_traffic.parquet:/app/datasets/synthetic/v2_1/historical_traffic.parquet:ro" \
#     -v "$PWD/datasets/synthetic/v2_1/traffic_features.parquet:/app/datasets/synthetic/v2_1/traffic_features.parquet:ro" \
#     -v "$PWD/datasets/synthetic/v2_1/traffic_targets.parquet:/app/datasets/synthetic/v2_1/traffic_targets.parquet:ro" \
#     transitiq-backend
#
# Why the repository root is the build context: the backend imports the canonical engine
# (scripts/generation, scripts/diagnostics/sim_harness.py) and reads config/ and the
# committed datasets/ relative to the project root. Phase 2B impact jobs also use
# experiments/phase2b. The large local-only Parquet files
# (gitignored, ~360 MB) are NOT baked into the image; mount them read-only as above.
# One uvicorn worker only: rate limiter, metrics, event bus and WebSocket registry are
# process-local (backend/docs/security_reliability_report.md, section 6).

# Stage 1: build the frontend (static files only; Node is not in the final image).
FROM node:24-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: runtime.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TRANSITIQ_ENVIRONMENT=production \
    TRANSITIQ_PROJECT_ROOT=/app \
    TRANSITIQ_DATABASE_URL=sqlite:////app/backend/var/transitiq.db \
    TRANSITIQ_SIM_RUNS_DIR=/app/backend/var/runs \
    TRANSITIQ_LOG_FORMAT=json

WORKDIR /app

# Pinned dependencies: backend web stack + the data/engine stack of the root requirements
# (development-only tools removed: osmnx downloads, matplotlib, requests, pytest).
COPY backend/requirements.txt backend/requirements.txt
COPY requirements.txt requirements-root.txt
RUN grep -vE '^(osmnx|matplotlib|requests|pytest|xgboost)==' requirements-root.txt > requirements-runtime.txt \
    && pip --isolated install -r backend/requirements.txt -r requirements-runtime.txt \
    && pip --isolated install xgboost-cpu==3.5.0 \
    && rm requirements-root.txt

RUN groupadd --system --gid 10001 transitiq \
    && useradd --system --uid 10001 --gid transitiq --home-dir /app --shell /usr/sbin/nologin transitiq

COPY config/ config/
COPY scripts/ scripts/
COPY experiments/phase2b/ experiments/phase2b/
COPY ml/ ml/
COPY models/ models/
COPY datasets/ datasets/
# The traffic tables are stored through Git LFS. Fail the image build if checkout supplied
# LFS pointer text instead of the Parquet objects.
RUN python -c "import pyarrow.parquet as pq; from pathlib import Path; root=Path('datasets/synthetic/v2_1'); [pq.ParquetFile(str(root / name)) for name in ('historical_traffic.parquet', 'traffic_features.parquet', 'traffic_targets.parquet')]"
COPY backend/ backend/
COPY --from=frontend /build/dist/ frontend/dist/

RUN mkdir -p /app/backend/var/runs && chown -R transitiq:transitiq /app/backend/var

USER transitiq
WORKDIR /app/backend
EXPOSE 8900
VOLUME ["/app/backend/var"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8900/api/v1/health/live', timeout=4).status == 200 else 1)"

# Exec form: uvicorn is PID 1 and receives SIGTERM for a graceful shutdown.
CMD ["python", "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", \
     "--port", "8900", "--workers", "1", "--no-access-log", "--timeout-graceful-shutdown", "20"]
