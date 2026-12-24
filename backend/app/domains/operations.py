"""Operational domains: incidents and closures (F08; C5), emergency requests (F09, F19)
and congestion alerts (F11).

Incidents and emergency requests will be persisted in SQLite by Phase 2B. Their tables
are **not** created in Phase 2A because their columns depend on the scenario and
incident datasets (``datasets/scenarios/incident_library.parquet``,
``datasets/supplementary/emergency_requests.parquet``).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import Field

from app.core.timeutils import DhakaDatetime
from app.domains.base import (
    Coordinate,
    DomainInfo,
    ProvisionalModel,
    RoadId,
    UnavailableService,
)

INCIDENTS_INFO = DomainInfo(
    name="incidents",
    title="Incidents and road restrictions",
    dependency="requires the Phase 2B incident service, simulation engine and incident store",
    features=("F08",),
    challenges=("C5",),
)
EMERGENCY_INFO = DomainInfo(
    name="emergency_requests",
    title="Emergency response",
    dependency="requires the Phase 2B emergency routing service and hospital access data",
    features=("F09", "F19"),
    challenges=("C2", "C5"),
)
ALERTS_INFO = DomainInfo(
    name="alerts",
    title="Congestion alerts",
    dependency="requires the Phase 2B alert service and prediction service",
    features=("F11",),
    challenges=("C1",),
)


class IncidentType(StrEnum):
    """Incident types of ``datasets/scenarios/incident_library.parquet`` (plus legacy names)."""

    MINOR_ACCIDENT = "minor_accident"
    MAJOR_ACCIDENT = "major_accident"
    VEHICLE_BREAKDOWN = "vehicle_breakdown"
    SIGNAL_FAILURE = "signal_failure"
    COMPLETE_ROAD_CLOSURE = "complete_road_closure"
    WATERLOGGING = "waterlogging"
    ROAD_CONSTRUCTION = "road_construction"
    PUBLIC_GATHERING = "public_gathering"
    ROAD_WORKS = "road_works"
    ROAD_CLOSURE = "road_closure"


class IncidentSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CLOSURE = "closure"


class IncidentCreate(ProvisionalModel):
    """Create an incident directly or from a library template (``template_id``, e.g. INC001).

    With a template, omitted fields come from the template; the start is still ``start``
    (templates carry a time of day, not a date). Without one, ``road_id``, ``type``,
    ``capacity_multiplier`` and ``duration_min`` are required. ``capacity_multiplier`` 0
    means a full closure.
    """

    road_id: RoadId | None = None
    type: IncidentType | None = None
    capacity_multiplier: float | None = Field(default=None, ge=0, le=1,
                                              description="0 means a full closure")
    speed_multiplier: float | None = Field(default=None, gt=0, le=1)
    severity: IncidentSeverity | None = None
    start: Literal["now"] | DhakaDatetime = "now"
    duration_min: int | None = Field(default=None, ge=5, le=720)
    template_id: str | None = Field(default=None, pattern=r"^INC\d{3}$")
    description: str | None = Field(default=None, max_length=280)


class IncidentUpdate(ProvisionalModel):
    """Partial update of a scheduled or active incident."""

    capacity_multiplier: float | None = Field(default=None, ge=0, le=1)
    speed_multiplier: float | None = Field(default=None, gt=0, le=1)
    severity: IncidentSeverity | None = None
    duration_min: int | None = Field(default=None, ge=5, le=720)
    description: str | None = Field(default=None, max_length=280)


class Incident(ProvisionalModel):
    """An incident; ``status`` is derived: scheduled (start in the future), active, cleared
    (cleared by an operator, or ended: ``clear_reason`` tells which)."""

    incident_id: str
    road_id: RoadId
    sim_edge_index: int | None = None
    type: IncidentType
    severity: IncidentSeverity | None = None
    capacity_multiplier: float
    speed_multiplier: float = 1.0
    closed: bool = False
    start: DhakaDatetime
    end: DhakaDatetime | None = None
    duration_min: int
    status: Literal["scheduled", "active", "cleared"]
    clear_reason: Literal["operator", "expired"] | None = None
    template_id: str | None = None
    description: str | None = None
    created_by: str | None = None
    created_at: DhakaDatetime | None = None
    cleared_at: DhakaDatetime | None = None


class EmergencyStrategy(StrEnum):
    E1 = "E1"
    E2 = "E2"
    E3 = "E3"


class EmergencyRequestCreate(ProvisionalModel):
    """PROVISIONAL. Strategies E1-E3 are defined by Phase 2B; signal priority is simulated."""

    origin: Coordinate
    hospital_id: str | None = Field(default=None, max_length=64)
    vehicle_class: str = Field(default="ambulance", max_length=32)
    strategies: list[EmergencyStrategy] = Field(default_factory=lambda: [EmergencyStrategy.E1],
                                                min_length=1, max_length=3)


class EmergencyResponse(ProvisionalModel):
    """PROVISIONAL."""

    request_id: str
    hospital_id: str | None
    results: list[dict[str, Any]]


class AlertLevel(StrEnum):
    NORMAL = "normal"
    WATCH = "watch"
    WARNING = "warning"
    CRITICAL = "critical"
    CLOSED = "closed"


class CongestionAlert(ProvisionalModel):
    """PROVISIONAL."""

    alert_id: str
    road_id: RoadId
    level: AlertLevel
    horizon_min: int
    confidence: float = Field(ge=0, le=1)
    issued_at: DhakaDatetime
    # Phase 2B (optional, backward compatible): alert kind, validity, freshness and acknowledgement
    kind: Literal["current", "forecast"] | None = None
    expires_at: DhakaDatetime | None = None
    data_age_s: int | None = Field(default=None, ge=0)
    stale: bool | None = None
    acknowledged: bool = False
    source: str | None = None


class IncidentRepository(Protocol):
    """SQLite-backed store for incidents (Phase 2B creates its migration)."""

    def list_page(self, limit: int, offset: int, status: str | None) -> tuple[list[Incident], int]: ...
    def add(self, incident: Incident) -> Incident: ...
    def get(self, incident_id: str) -> Incident | None: ...
    def clear(self, incident_id: str) -> bool: ...


class IncidentService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def list_incidents(self, limit: int, offset: int, status: str | None) -> tuple[list[Incident], int]: ...
    def create(self, request: IncidentCreate, actor: str) -> Incident: ...
    def clear(self, incident_id: str, actor: str) -> None: ...
    # Phase 2B extensions (implemented by app/services/incidents.py):
    # def get(self, incident_id: str) -> Incident: ...
    # def update(self, incident_id: str, request: IncidentUpdate, actor: str) -> Incident: ...
    # def active_effects(self, at_interval: int | None = None) -> dict[str, dict]: ...


class EmergencyService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def submit(self, request: EmergencyRequestCreate, actor: str) -> EmergencyResponse: ...
    def get(self, request_id: str) -> EmergencyResponse: ...


class AlertService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def active_alerts(self, min_level: AlertLevel | None) -> list[CongestionAlert]: ...


class UnavailableIncidentService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(INCIDENTS_INFO)

    def list_incidents(self, limit: int, offset: int, status: str | None) -> tuple[list[Incident], int]:
        self._unavailable("list_incidents")

    def create(self, request: IncidentCreate, actor: str) -> Incident:
        self._unavailable("create")

    def clear(self, incident_id: str, actor: str) -> None:
        self._unavailable("clear")


class UnavailableEmergencyService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(EMERGENCY_INFO)

    def submit(self, request: EmergencyRequestCreate, actor: str) -> EmergencyResponse:
        self._unavailable("submit")

    def get(self, request_id: str) -> EmergencyResponse:
        self._unavailable("get")


class UnavailableAlertService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(ALERTS_INFO)

    def active_alerts(self, min_level: AlertLevel | None) -> list[CongestionAlert]:
        self._unavailable("active_alerts")
