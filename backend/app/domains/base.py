"""Shared building blocks for domain services and provisional contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, NoReturn, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.errors import ServiceNotImplementedError
from app.core.timeutils import DhakaDatetime

PROVISIONAL_NOTE = (
    "PROVISIONAL contract (Phase 2A). Field names follow docs/api_specification.md and may "
    "change when Phase 2B binds them to verified dataset columns."
)


class ServiceStatus(StrEnum):
    AVAILABLE = "available"
    DEGRADED = "degraded"
    NOT_IMPLEMENTED = "not_implemented"
    ERROR = "error"


@dataclass(frozen=True)
class DomainInfo:
    name: str
    title: str
    dependency: str
    features: tuple[str, ...] = ()
    challenges: tuple[str, ...] = ()


@runtime_checkable
class DomainService(Protocol):
    info: DomainInfo

    def status(self) -> ServiceStatus: ...


class UnavailableService:
    """Base for placeholder services. Every operation raises 501 ``NOT_IMPLEMENTED``."""

    implementation = "unavailable-placeholder"

    def __init__(self, info: DomainInfo) -> None:
        self.info = info

    def status(self) -> ServiceStatus:
        return ServiceStatus.NOT_IMPLEMENTED

    def _unavailable(self, operation: str) -> NoReturn:
        raise ServiceNotImplementedError(self.info.name, self.info.dependency, operation)


class ProvisionalModel(BaseModel):
    """Base class of every PROVISIONAL domain contract."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"x-contract-status": "provisional", "x-contract-note": PROVISIONAL_NOTE},
    )


#: ``road_id = "{u}_{v}_{key}"`` (OSM source node, target node, multigraph key).
RoadId = Annotated[
    str,
    StringConstraints(pattern=r"^\d{1,20}_\d{1,20}_\d{1,4}$", max_length=48),
]


class Coordinate(ProvisionalModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Freshness(ProvisionalModel):
    """Freshness fields carried by every traffic payload (stale if data_age_s > 600)."""

    as_of: DhakaDatetime
    data_age_s: int = Field(ge=0)
    stale: bool
    time_basis: str | None = Field(
        default=None,
        description="'replay' = stored SYNTHETIC V2.1 history (not live Dhaka traffic); "
        "'simulation' = interactive engine time.",
    )
    dataset_version: str | None = None
    data_source: str | None = None
    synthetic: bool = True


def parse_road_ids(raw: str | None, limit: int = 1000) -> list[str] | None:
    """Parse and validate a comma-separated ``road_ids`` query value."""
    import re

    from app.core.errors import AppError

    if raw is None or raw.strip() == "":
        return None
    items = [item.strip() for item in raw.split(",") if item.strip()]
    if len(items) > limit:
        raise AppError(422, "VALIDATION_ERROR", f"At most {limit} road_ids are allowed.",
                       {"limit": limit})
    pattern = re.compile(r"^\d{1,20}_\d{1,20}_\d{1,4}$")
    invalid = [item for item in items if not pattern.match(item)][:10]
    if invalid:
        raise AppError(422, "VALIDATION_ERROR", "road_ids must use the '{u}_{v}_{key}' format.",
                       {"invalid": invalid})
    return items
