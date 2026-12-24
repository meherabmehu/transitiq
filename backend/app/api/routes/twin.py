"""Digital-twin paired comparisons (simulation only): ``/twin/...``.

Admin creates, re-runs (deterministic reset) and cancels comparisons; traffic and emergency
operators (and admin) read status, KPIs, time series and synchronized playback frames.
Every payload is simulated (``simulated: true``) and states its execution mode.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, status

from app.core.container import ContainerDep
from app.core.errors import ServiceNotImplementedError, error_responses
from app.core.security import AdminPrincipal, EmergencyOperatorPrincipal, OperatorPrincipal
from app.services.twin_compare import (
    INFO,
    ComparisonRequest,
    EmergencyProbeRequest,
    scenario_capabilities,
)

router = APIRouter(prefix="/twin", tags=["digital twin"])

PROTECTED = error_responses(401, 403, 404, 409, 422, 429, 501)
ComparisonId = Annotated[str, Path(pattern=r"^cmp_[A-Za-z0-9_]{1,60}$")]


def get_comparison_service(container: ContainerDep) -> Any:
    try:
        return container.services.get(INFO.name)
    except LookupError:
        raise ServiceNotImplementedError(INFO.name, INFO.dependency) from None


Service = Annotated[Any, Depends(get_comparison_service)]


@router.get("/scenarios/capabilities", summary="What the twin applies for each scenario S01-S20")
def capabilities() -> dict[str, Any]:
    return scenario_capabilities()


@router.post("/comparisons", status_code=status.HTTP_202_ACCEPTED, responses=PROTECTED,
             summary="Queue a paired baseline-vs-treatment comparison (admin)")
def create_comparison(body: ComparisonRequest, principal: AdminPrincipal,
                      service: Service) -> dict[str, Any]:
    return service.create(body, principal)


@router.post("/emergency-probes", status_code=status.HTTP_202_ACCEPTED, responses=PROTECTED,
             summary="Queue E1 vs E2 emergency probes on one simulated trajectory (emergency operator)")
def create_emergency_probe(body: EmergencyProbeRequest, principal: EmergencyOperatorPrincipal,
                           service: Service) -> dict[str, Any]:
    return service.create_emergency(body, principal)


@router.get("/comparisons", responses=PROTECTED, summary="Recent comparisons (operator)")
def list_comparisons(_principal: OperatorPrincipal, service: Service,
                     limit: Annotated[int, Query(ge=1, le=50)] = 20) -> list[dict[str, Any]]:
    return service.list(limit)


@router.get("/comparisons/{comparison_id}", responses=PROTECTED,
            summary="Comparison status, paired KPIs and deltas (operator)")
def get_comparison(comparison_id: ComparisonId, _principal: OperatorPrincipal,
                   service: Service) -> dict[str, Any]:
    data = service.get(comparison_id)
    result = data.get("result")
    if result:  # the time series has its own endpoint
        data = {**data, "result": {k: v for k, v in result.items() if k != "timeseries"}}
    return data


@router.get("/comparisons/{comparison_id}/timeseries", responses=PROTECTED,
            summary="Per-interval paired time series (operator)")
def comparison_timeseries(comparison_id: ComparisonId, _principal: OperatorPrincipal,
                          service: Service) -> dict[str, Any]:
    return service.timeseries(comparison_id)


@router.get("/comparisons/{comparison_id}/frames", responses=PROTECTED,
            summary="Synchronized playback frames: both sides and deltas by interval (operator)")
def comparison_frames(comparison_id: ComparisonId, _principal: OperatorPrincipal,
                      service: Service,
                      from_interval: Annotated[int | None, Query(ge=0, le=287)] = None,
                      limit: Annotated[int, Query(ge=1, le=48)] = 12) -> dict[str, Any]:
    return service.frames(comparison_id, from_interval, limit)


@router.post("/comparisons/{comparison_id}/rerun", status_code=status.HTTP_202_ACCEPTED,
             responses=PROTECTED, summary="Deterministic reset: re-run with the same inputs (admin)")
def rerun_comparison(comparison_id: ComparisonId, principal: AdminPrincipal,
                     service: Service) -> dict[str, Any]:
    return service.rerun(comparison_id, principal)


@router.post("/comparisons/{comparison_id}/cancel", responses=PROTECTED,
             summary="Cancel a queued or running comparison (admin)")
def cancel_comparison(comparison_id: ComparisonId, principal: AdminPrincipal,
                      service: Service) -> dict[str, Any]:
    return service.cancel(comparison_id, principal)
