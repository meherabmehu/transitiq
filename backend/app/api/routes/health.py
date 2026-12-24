"""Liveness and readiness endpoints. Every reported state is measured, never assumed."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.container import ContainerDep, ServiceContainer
from app.core.timeutils import DhakaDatetime, now_dhaka

router = APIRouter(tags=["health"])
legacy_router = APIRouter(tags=["health"])


class LivenessResponse(BaseModel):
    status: str
    service: str
    version: str
    environment: str
    timestamp: DhakaDatetime
    uptime_s: float


class LegacyHealthResponse(BaseModel):
    """``GET /api/health`` from docs/api_specification.md, reporting real Phase 2A states."""

    status: str
    version: str
    network_loaded: bool
    model_loaded: bool
    simulation: str
    readiness_url: str


class ReadinessResponse(BaseModel):
    status: str
    version: str
    environment: str
    timestamp: DhakaDatetime
    checks: dict[str, dict[str, Any]]
    services: list[dict[str, Any]]


def _liveness(container: ServiceContainer) -> LivenessResponse:
    settings = container.settings
    return LivenessResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment.value,
        timestamp=now_dhaka(),
        uptime_s=container.metrics.snapshot()["uptime_s"],
    )


@router.get("/health/live", response_model=LivenessResponse, summary="Liveness probe")
def live(container: ContainerDep) -> LivenessResponse:
    """The process is up and serving requests. No dependency is checked."""
    return _liveness(container)


@legacy_router.get(
    "/api/health", response_model=LegacyHealthResponse, summary="Liveness (unversioned alias)"
)
def legacy_health(container: ContainerDep) -> LegacyHealthResponse:
    """Unversioned alias named in docs/api_specification.md.

    ``network_loaded`` / ``model_loaded`` are false and ``simulation`` is ``not_available``
    because those Phase 2B components do not exist yet (they have not failed).
    """
    settings = container.settings
    return LegacyHealthResponse(
        status="ok",
        version=settings.app_version,
        network_loaded=False,
        model_loaded=False,
        simulation="not_available",
        readiness_url=f"{settings.api_prefix}/health/ready",
    )


def _registry_check(container: ServiceContainer) -> dict[str, Any]:
    settings = container.settings
    path = settings.resolved_dataset_registry_path
    present = path.is_file()
    return {
        "status": "present" if present else "missing",
        "required": settings.require_dataset_registry,
        "path": path.relative_to(settings.project_root).as_posix()
        if path.is_relative_to(settings.project_root)
        else path.name,
        "loaded": False,
        "note": "existence check only; datasets are not loaded in Phase 2A",
    }


def run_readiness(container: ServiceContainer) -> tuple[bool, dict[str, dict[str, Any]]]:
    database = container.database
    checks: dict[str, dict[str, Any]] = {}
    db = database.check_connection()
    checks["database"] = {**db, "required": True}
    if db["status"] == "ok":
        migrations = database.migration_status()
    else:
        migrations = {"status": "unknown", "reason": "database unreachable"}
    checks["migrations"] = {**migrations, "required": True}
    checks["spatial"] = {**database.check_spatial(), "required": False}
    checks["dataset_registry"] = _registry_check(container)
    checks["websocket"] = {
        "status": "enabled" if container.settings.ws_enabled else "disabled",
        "required": False,
        "active_connections": container.connections.active_count,
    }
    checks["authentication"] = {
        "status": "configured" if container.authenticator.configured else "not_configured",
        "required": False,
        "note": None if container.authenticator.configured
        else "protected endpoints fail closed until token digests are configured",
    }
    ready = (
        checks["database"]["status"] == "ok"
        and checks["migrations"]["status"] == "up_to_date"
        and (not checks["dataset_registry"]["required"]
             or checks["dataset_registry"]["status"] == "present")
    )
    return ready, checks


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe",
    responses={503: {"model": ReadinessResponse, "description": "A required check failed"}},
)
def ready(container: ContainerDep) -> JSONResponse:
    """Database connectivity, migration state, dataset registry presence and service status.

    Domain services report ``not_implemented`` until Phase 2B; that does not make the
    infrastructure unready.
    """
    is_ready, checks = run_readiness(container)
    settings = container.settings
    body = ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        version=settings.app_version,
        environment=settings.environment.value,
        timestamp=now_dhaka(),
        checks=checks,
        services=container.services.report(),
    )
    return JSONResponse(status_code=200 if is_ready else 503, content=body.model_dump(mode="json"))

