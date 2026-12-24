"""Application factory.

Run (from ``backend/``)::

    ../.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --no-access-log
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool

from app.api.routes import domains, health, realtime, system, twin
from app.core.config import Settings, get_settings
from app.core.container import ServiceContainer
from app.core.errors import AppError, install_exception_handlers
from app.core.logging import configure_logging
from app.core.metrics import MetricsRegistry
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import TokenAuthenticator
from app.db.database import Database
from app.domains.registry import ServiceRegistry, build_default_registry
from app.middleware.limits import BodySizeLimitMiddleware, RateLimitMiddleware, TimeoutMiddleware
from app.middleware.request_context import (
    REQUEST_ID_HEADER,
    TIMING_HEADER,
    RequestContextMiddleware,
    build_route_labels,
)
from app.realtime.bus import EventBus
from app.realtime.manager import CLOSE_GOING_AWAY, ConnectionManager

logger = logging.getLogger("transitiq.startup")

API_DESCRIPTION = """
TransitIQ backend (Phase 2B): predictive urban mobility intelligence on the SYNTHETIC V2.1
dataset of the Farmgate / Agargaon / Bijoy Sarani / Mohakhali study area.

Data-backed domains are served when the dataset registry is present; a domain whose
service could not start answers `501 NOT_IMPLEMENTED` (see `GET /system/services`).
Traffic is **replayed synthetic history** or **interactive simulation**, never live Dhaka
traffic. No endpoint returns fabricated traffic data, predictions or routes.
"""


def _startup(container: ServiceContainer) -> None:
    settings = container.settings
    database = container.database
    logger.info("starting TransitIQ backend", extra={"settings": settings.safe_summary()})
    if settings.db_auto_migrate:
        database.upgrade_to_head()
        logger.info("database migrations applied (auto-migrate)")
    db_check = database.check_connection()
    registry_present = settings.resolved_dataset_registry_path.is_file()
    if registry_present and settings.data_services_enabled:
        from app.services.runtime import build_runtime

        try:
            container.runtime = build_runtime(container)
        except Exception as exc:  # noqa: BLE001 - a broken dataset degrades the API, never crashes it
            container.runtime = None
            container.runtime_error = f"{type(exc).__name__}: {exc}"
            logger.error("data runtime unavailable; data-backed domains stay 501",
                         extra={"error": container.runtime_error})
        rt = container.runtime
        if rt is not None:
            logger.info("data runtime ready", extra={
                "dataset_version": rt.ctx.version, "timings_s": rt.timings_s, "optional_errors": rt.errors,
                "verification": (rt.verification or {}).get("status")})
    if settings.require_dataset_registry and not registry_present:
        raise RuntimeError("dataset registry is required but missing: "
                           f"{settings.resolved_dataset_registry_path}")
    logger.info(
        "startup diagnostics",
        extra={
            "database": db_check,
            "migrations": database.migration_status() if db_check["status"] == "ok" else None,
            "dataset_registry_present": registry_present,
            "services": {row["name"]: row["status"] for row in container.services.report()},
            "auth_configured": container.authenticator.configured,
        },
    )
    if not container.authenticator.configured:
        logger.warning("no auth token digests configured: protected endpoints fail closed")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    container: ServiceContainer = app.state.container
    container.database = Database(container.settings)
    unsubscribe = container.event_bus.subscribe(container.connections.deliver)
    container.connections.reopen()
    try:
        await run_in_threadpool(_startup, container)
        if container.runtime is not None and container.settings.ws_broadcast_enabled:
            from app.realtime.broadcaster import ReplayBroadcaster

            broadcaster = ReplayBroadcaster(container.runtime, container.event_bus,
                                            container.settings.ws_broadcast_poll_s)
            container.runtime.services["_broadcaster"] = broadcaster
            broadcaster.start()
        yield
    finally:
        runtime = container.runtime
        broadcaster = runtime.services.pop("_broadcaster", None) if runtime is not None else None
        if broadcaster is not None:
            await broadcaster.stop()
        unsubscribe()
        closed = await container.connections.close_all(code=CLOSE_GOING_AWAY)
        for name, svc in (runtime.services.items() if runtime is not None else ()):
            close = getattr(svc, "close", None)
            if callable(close):
                try:
                    await run_in_threadpool(close)
                    logger.info("service stopped", extra={"service": name})
                except Exception:  # noqa: BLE001 - shutdown must continue
                    logger.exception("service failed to stop", extra={"service": name})
        container.database.dispose()
        logger.info("database disposed")
        logger.info("shutdown complete", extra={"websockets_closed": closed})


_DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def mount_frontend(app: FastAPI, dist: Path) -> bool:
    """Serve the built single-page application at / (index.html for client-side routes).

    Paths under /api are never shadowed. Nothing is mounted when the build folder is absent.
    """
    index = dist / "index.html"
    if not index.is_file():
        logger.info("frontend build not found at %s; serving the API only", dist)
        return False
    root = dist.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise AppError(404, "NOT_FOUND", "Not found.")
        candidate = (root / path).resolve() if path else index
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return True


def create_app(
    settings: Settings | None = None, *, registry: ServiceRegistry | None = None
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    prefix = settings.api_prefix
    docs = settings.docs_active

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=API_DESCRIPTION,
        debug=False,  # never render tracebacks in responses, whatever settings.debug says
        lifespan=lifespan,
        docs_url=f"{prefix}/docs" if docs else None,
        redoc_url=f"{prefix}/redoc" if docs else None,
        openapi_url=f"{prefix}/openapi.json" if docs else None,
    )

    metrics = MetricsRegistry()
    limiter = SlidingWindowRateLimiter(
        settings.rate_limit_requests, settings.rate_limit_window_s, settings.rate_limit_max_clients
    )
    app.state.container = ServiceContainer(
        settings=settings,
        database=None,  # type: ignore[arg-type]  # created in the lifespan (startup)
        services=registry or build_default_registry(),
        event_bus=EventBus(),
        connections=ConnectionManager(settings, metrics),
        metrics=metrics,
        rate_limiter=limiter,
        authenticator=TokenAuthenticator(settings.auth_tokens),
    )

    install_exception_handlers(app)

    api = APIRouter(prefix=prefix)
    api.include_router(health.router)
    api.include_router(system.router)
    api.include_router(domains.router)
    api.include_router(twin.router)
    if settings.ws_enabled:
        api.include_router(realtime.router)
    app.include_router(api)
    app.include_router(health.legacy_router)
    if settings.serve_frontend:
        mount_frontend(app, settings.frontend_dist or _DEFAULT_FRONTEND_DIST)

    # Middleware: the last added is the outermost.
    if settings.request_timeout_s:
        app.add_middleware(TimeoutMiddleware, timeout_s=settings.request_timeout_s)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    if settings.rate_limit_enabled:
        app.add_middleware(
            RateLimitMiddleware,
            limiter=limiter,
            exempt_paths=("/api/health", f"{prefix}/health/live"),
            trust_forwarded_for=settings.trust_forwarded_for,
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=settings.cors_allow_credentials,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER, TIMING_HEADER, "Retry-After",
                        "X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset"],
        max_age=600,
    )
    app.state.route_labels = build_route_labels(app.routes)
    app.add_middleware(
        RequestContextMiddleware,
        metrics=metrics,
        hsts=settings.hsts_enabled,
        route_labels=app.state.route_labels,
    )
    return app
