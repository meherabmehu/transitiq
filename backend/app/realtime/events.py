"""Typed event envelope shared by the event bus and WebSocket clients.

Control messages have ``channel=null``. Infrastructure test events are labelled
(``type="infrastructure.test"``, ``test=true``). Phase 2B services publish real events on
their channels (e.g. ``incident.created`` on ``incidents``, ``closure.updated`` on
``closures``, ``simulation.frame`` on ``simulation``) with ``test=false``.
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from app.core.timeutils import DhakaDatetime, now_dhaka


class Channel(StrEnum):
    TRAFFIC = "traffic"
    ALERTS = "alerts"
    INCIDENTS = "incidents"
    CLOSURES = "closures"
    ROUTES = "routes"
    EMERGENCY = "emergency"
    SIMULATION = "simulation"
    NETWORK_HEALTH = "network_health"


class EventType(StrEnum):
    # Control messages (channel is null)
    CONNECTION_ACK = "connection.ack"
    AUTH_ACK = "auth.ack"
    SUBSCRIPTION_ACK = "subscription.ack"
    HEARTBEAT = "heartbeat"
    PONG = "pong"
    ERROR = "error"
    # Verification only
    INFRASTRUCTURE_TEST = "infrastructure.test"


TEST_EVENT_NOTICE = (
    "Infrastructure verification event. It carries no traffic, prediction or routing data."
)


class EventEnvelope(BaseModel):
    """Every server-to-client WebSocket message uses this envelope."""

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    type: str
    channel: Channel | None = None
    emitted_at: DhakaDatetime = Field(default_factory=now_dhaka)
    payload: dict[str, Any] = Field(default_factory=dict)
    test: bool = False


def control_event(event_type: EventType, payload: dict[str, Any] | None = None) -> EventEnvelope:
    return EventEnvelope(type=event_type.value, payload=payload or {})


def make_test_event(channel: Channel, message: str | None = None) -> EventEnvelope:
    payload: dict[str, Any] = {"notice": TEST_EVENT_NOTICE}
    if message:
        payload["message"] = message
    return EventEnvelope(
        type=EventType.INFRASTRUCTURE_TEST.value, channel=channel, payload=payload, test=True
    )
