"""Operational endpoints: metrics, service registry, admin audit log, test events."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.api.pagination import Page, PageParams
from app.core.container import ContainerDep
from app.core.errors import AppError, error_responses
from app.core.security import AdminPrincipal, OperatorPrincipal, Principal, get_principal
from app.core.timeutils import DhakaDatetime
from app.db.database import Database
from app.db.models import AdminAuditLog
from app.db.session import DbSession
from app.realtime.events import Channel, make_test_event

router = APIRouter(prefix="/system", tags=["system"])

_AUTH_ERRORS = error_responses(401, 403, 429)


class ServiceStatusRow(BaseModel):
    name: str
    title: str
    status: str
    implementation: str
    dependency: str | None
    features: list[str]
    challenges: list[str]


class AuditEntry(BaseModel):
    id: int
    occurred_at: DhakaDatetime
    actor: str
    role: str
    action: str
    target: str | None
    request_id: str | None
    details: dict[str, Any]


class InfraTestEventRequest(BaseModel):
    channel: Channel
    message: str | None = Field(default=None, max_length=200)


class InfraTestEventResponse(BaseModel):
    event_id: str
    type: str
    channel: Channel
    test: bool
    deliveries: int
    subscribers: int


class SessionInfo(BaseModel):
    authenticated: bool
    name: str
    role: str
    auth_configured: bool


@router.get(
    "/session",
    response_model=SessionInfo,
    responses=error_responses(401),
    summary="Who the bearer token belongs to (role only; the token is never echoed)",
)
def session_info(container: ContainerDep, principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Lets a client show role-appropriate controls. Authorization stays on every protected route."""
    return {"authenticated": principal.is_authenticated, "name": principal.name,
            "role": principal.role.value, "auth_configured": container.authenticator.configured}


@router.get("/services", response_model=list[ServiceStatusRow], summary="Domain service status")
def list_services(container: ContainerDep) -> list[dict[str, Any]]:
    """Status of every registered domain service (``not_implemented`` until Phase 2B)."""
    return container.services.report()


@router.get(
    "/metrics",
    summary="In-process request metrics (operators and admins)",
    responses=_AUTH_ERRORS,
)
def metrics(container: ContainerDep, _principal: OperatorPrincipal) -> dict[str, Any]:
    if not container.settings.feature_metrics_endpoint:
        raise AppError(404, "NOT_FOUND", "The metrics endpoint is disabled.")
    snapshot = container.metrics.snapshot(ws_connections=container.connections.active_count)
    snapshot["rate_limiter"] = {"tracked_clients": container.rate_limiter.tracked_clients}
    return snapshot


@router.get(
    "/audit-log",
    response_model=Page[AuditEntry],
    summary="Admin audit log (paginated)",
    responses=_AUTH_ERRORS,
)
def audit_log(session: DbSession, page: PageParams, _principal: AdminPrincipal) -> Page[AuditEntry]:
    total = session.scalar(select(func.count()).select_from(AdminAuditLog)) or 0
    rows = session.scalars(
        select(AdminAuditLog)
        .order_by(AdminAuditLog.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    items = [
        AuditEntry(
            id=row.id,
            occurred_at=row.occurred_at,
            actor=row.actor,
            role=row.role,
            action=row.action,
            target=row.target,
            request_id=row.request_id,
            details=json.loads(row.details_json or "{}"),
        )
        for row in rows
    ]
    return Page[AuditEntry].build(items, page, total)


def record_audit(
    database: Database,
    principal: Principal,
    action: str,
    target: str | None,
    request_id: str | None,
    details: dict[str, Any],
) -> None:
    with database.transaction() as session:
        session.add(
            AdminAuditLog(
                actor=principal.name,
                role=principal.role.value,
                action=action,
                target=target,
                request_id=request_id,
                details_json=json.dumps(details, default=str),
            )
        )


@router.post(
    "/test-events",
    response_model=InfraTestEventResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Publish an infrastructure test event (admin)",
    responses=error_responses(401, 403, 404, 422, 429),
)
async def publish_test_event(
    body: InfraTestEventRequest, request: Request, container: ContainerDep, principal: AdminPrincipal
) -> InfraTestEventResponse:
    """Publish a clearly labelled ``infrastructure.test`` event (``test: true``) to one channel.

    For verifying WebSocket delivery only; the payload contains no traffic data.
    """
    if not container.settings.feature_test_events:
        raise AppError(404, "NOT_FOUND", "Test events are disabled on this server.")
    event = make_test_event(body.channel, body.message)
    deliveries = await container.event_bus.publish(event)
    await run_in_threadpool(
        record_audit,
        container.database,
        principal,
        "infrastructure.test_event",
        body.channel.value,
        request.state.request_id,
        {"event_id": event.event_id, "deliveries": deliveries},
    )
    return InfraTestEventResponse(
        event_id=event.event_id,
        type=event.type,
        channel=body.channel,
        test=True,
        deliveries=deliveries,
        subscribers=container.connections.subscriber_count(body.channel),
    )
