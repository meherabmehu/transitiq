"""Routing family: routes (F04, F13, F17; C2, C6), alternative routes (F05),
network optimization (F07; C3, C6) and network impact (F06).

Phase 2B: the routing engine and coordinator implement these protocols. Coverage checks
(simulation bounding box, 400 m snapping, 422 ``OUT_OF_COVERAGE``) belong to the routing
service because they need the network data; Phase 2A validates only request shape.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Protocol

from pydantic import Field

from app.core.timeutils import DhakaDatetime
from app.domains.base import (
    Coordinate,
    DomainInfo,
    ProvisionalModel,
    RoadId,
    UnavailableService,
)

ROUTES_INFO = DomainInfo(
    name="routes",
    title="Route recommendation",
    dependency="requires the Phase 2B routing engine and prediction service",
    features=("F04", "F13", "F17"),
    challenges=("C2", "C6"),
)
ALTERNATIVES_INFO = DomainInfo(
    name="alternative_routes",
    title="Alternative route comparison",
    dependency="requires the Phase 2B routing engine (diverse K-shortest paths)",
    features=("F05",),
    challenges=("C2",),
)
OPTIMIZATION_INFO = DomainInfo(
    name="network_optimization",
    title="Network-level optimization",
    dependency="requires the Phase 2B coordinator (marginal-cost assignment with fairness)",
    features=("F07", "F13"),
    challenges=("C3", "C6", "C8"),
)
IMPACT_INFO = DomainInfo(
    name="network_impact",
    title="Network impact analysis",
    dependency="requires the Phase 2B simulation service with a diversion controller",
    features=("F06",),
    challenges=("C3",),
)


class RouteMode(StrEnum):
    FASTEST = "fastest"
    BALANCED = "balanced"
    COOPERATIVE = "cooperative"


class RouteRequest(ProvisionalModel):
    """PROVISIONAL. Route recommendation request (docs/api_specification.md POST /api/routes)."""

    origin: Coordinate
    destination: Coordinate
    departure_time: DhakaDatetime | None = None
    mode: RouteMode = RouteMode.BALANCED
    alternatives: int = Field(default=3, ge=1, le=5)
    session_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    strategy: str | None = Field(default=None, pattern="^[A-F]$",
                                 description="Overrides mode: A-F as defined in docs/evaluation.md")
    fairness_epsilon: float | None = Field(default=None, ge=0, le=1)


class LineString(ProvisionalModel):
    type: str = Field(default="LineString", pattern="^LineString$")
    coordinates: list[list[float]]


class RouteOption(ProvisionalModel):
    """PROVISIONAL."""

    road_ids: list[RoadId]
    geometry: LineString
    distance_m: float = Field(ge=0)
    eta_s: float = Field(ge=0)
    eta_free_flow_s: float = Field(ge=0)
    predicted_detour_pct: float
    marginal_network_cost_s: float | None = None
    max_predicted_congestion: int | None = Field(default=None, ge=0, le=4)
    explanation: str
    eta_low_s: float | None = Field(default=None, ge=0)
    eta_high_s: float | None = Field(default=None, ge=0)
    reliability: str | None = None
    legal: bool = True
    u_turn_nodes: list[int] = Field(default_factory=list)
    eta_sources: list[str] = Field(default_factory=list)


class RouteResponse(ProvisionalModel):
    """PROVISIONAL."""

    as_of: DhakaDatetime
    stale: bool
    recommended_index: int | None
    fairness_fallback: bool
    routes: list[RouteOption]
    reason: str | None = None
    strategy: str | None = None
    assignment_id: str | None = None
    snapping: dict[str, Any] | None = None
    cost_basis: str | None = None
    prediction_model: str | None = None
    time_basis: str | None = None
    dataset_version: str | None = None
    synthetic: bool = True
    limitations: list[str] = Field(default_factory=list)


class AlternativeRoutesRequest(ProvisionalModel):
    """PROVISIONAL."""

    origin: Coordinate
    destination: Coordinate
    max_alternatives: int = Field(default=3, ge=1, le=5)
    max_overlap: float = Field(default=0.8, gt=0, le=1)


class ODPair(ProvisionalModel):
    origin_zone: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    destination_zone: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    vehicles: float = Field(gt=0, le=10_000)


class OptimizationRequest(ProvisionalModel):
    """PROVISIONAL. Weights of the multi-objective score (normalised by the service)."""

    window_min: int = Field(default=30, ge=5, le=240)
    weight_travel_time: float = Field(default=1.0, ge=0)
    weight_distance: float = Field(default=0.0, ge=0)
    weight_congestion: float = Field(default=0.5, ge=0)
    fairness_epsilon: float = Field(default=0.2, ge=0, le=1)
    od_pairs: list[ODPair] | None = Field(default=None, max_length=200)
    max_od_pairs: int = Field(default=20, ge=1, le=200)
    adoption_share: float = Field(default=1.0, ge=0, le=1)


class OptimizationPlan(ProvisionalModel):
    """PROVISIONAL."""

    plan_id: str
    as_of: DhakaDatetime
    objective: dict[str, float]
    assignments: list[dict[str, Any]]
    independent_assignments: list[dict[str, Any]] = Field(default_factory=list)
    method: str | None = None
    synthetic: bool = True


class RouteValidateRequest(ProvisionalModel):
    road_ids: list[RoadId] = Field(min_length=1, max_length=500)


class RerouteRequest(ProvisionalModel):
    road_ids: list[RoadId] = Field(min_length=1, max_length=500)
    position_index: int = Field(default=0, ge=0)
    session_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    strategy: str = Field(default="B", pattern="^[A-F]$")


class DiversionImpactRequest(ProvisionalModel):
    """PROVISIONAL. Divert a share of the traffic from one road and measure the network."""

    source_road_id: RoadId
    diversion_pct: float = Field(ge=0, le=100)
    start: DhakaDatetime | None = None
    duration_min: int = Field(default=60, ge=5, le=480)
    seed: int = Field(default=42, ge=0)


class DiversionImpactResult(ProvisionalModel):
    """PROVISIONAL."""

    source_road_id: RoadId
    diversion_pct: float
    delta_tstt_veh_h: float
    secondary_congestion_edges: int
    recovery_min: float | None
    affected_edges: list[dict[str, Any]]


class RoutingService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def recommend(self, request: RouteRequest) -> RouteResponse: ...


class AlternativeRoutesService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def alternatives(self, request: AlternativeRoutesRequest) -> RouteResponse: ...


class NetworkOptimizationService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def optimize(self, request: OptimizationRequest) -> OptimizationPlan: ...


class NetworkImpactService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def assess(self, request: DiversionImpactRequest) -> DiversionImpactResult: ...


class UnavailableRoutingService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(ROUTES_INFO)

    def recommend(self, request: RouteRequest) -> RouteResponse:
        self._unavailable("recommend")


class UnavailableAlternativeRoutesService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(ALTERNATIVES_INFO)

    def alternatives(self, request: AlternativeRoutesRequest) -> RouteResponse:
        self._unavailable("alternatives")


class UnavailableNetworkOptimizationService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(OPTIMIZATION_INFO)

    def optimize(self, request: OptimizationRequest) -> OptimizationPlan:
        self._unavailable("optimize")


class UnavailableNetworkImpactService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(IMPACT_INFO)

    def assess(self, request: DiversionImpactRequest) -> DiversionImpactResult:
        self._unavailable("assess")
