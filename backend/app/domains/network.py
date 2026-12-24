"""Road network domain (F01; challenges C5, T road network representation).

Phase 2B: implement ``RoadNetworkRepository`` on top of the registry-driven dataset loader
(``datasets/dataset_registry.json`` -> ``datasets/processed/road_edges.parquet`` etc.) and
the restriction-aware graph service, then register a real ``RoadNetworkService``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import Field

from app.domains.base import DomainInfo, ProvisionalModel, RoadId, UnavailableService

INFO = DomainInfo(
    name="road_network",
    title="Road network",
    dependency="requires the Phase 2B dataset loader and graph service",
    features=("F01",),
    challenges=("C5",),
)


class NetworkScope(StrEnum):
    SIM = "sim"
    FULL = "full"


class RoadSegment(ProvisionalModel):
    """PROVISIONAL. Static attributes of one directed edge."""

    road_id: RoadId
    road_name: str | None = None
    highway_class: str | None = None
    lanes: float | None = Field(default=None, ge=0)
    free_flow_speed_kph: float | None = Field(default=None, ge=0)
    capacity_vph: float | None = Field(default=None, ge=0)
    length_m: float | None = Field(default=None, ge=0)
    oneway: bool | None = None
    in_sim_subnetwork: bool | None = None
    sim_edge_index: int | None = None
    control_type: str | None = None
    is_junction_connector: bool | None = None
    source_node: int | None = None
    target_node: int | None = None
    geometry: dict[str, Any] | None = None
    criticality: dict[str, Any] | None = None


class NetworkFeatureCollection(ProvisionalModel):
    """PROVISIONAL. GeoJSON FeatureCollection of road segments."""

    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[dict[str, Any]]
    scope: NetworkScope


class RoadNetworkRepository(Protocol):
    """Data adapter over the processed network files (read-only)."""

    def iter_segments(self, scope: NetworkScope) -> list[RoadSegment]: ...
    def get_segment(self, road_id: str) -> RoadSegment | None: ...


class RoadNetworkService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def get_network(self, scope: NetworkScope) -> NetworkFeatureCollection: ...
    def get_road(self, road_id: str) -> RoadSegment: ...


class UnavailableRoadNetworkService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(INFO)

    def get_network(self, scope: NetworkScope) -> NetworkFeatureCollection:
        self._unavailable("get_network")

    def get_road(self, road_id: str) -> RoadSegment:
        self._unavailable("get_road")
