"""Traffic conditions (F02, F16; C7) and congestion predictions (F03, F11, F18; C1).

Phase 2B: a traffic state store fed by the simulation service (or a replay of the V2.1
history) implements ``TrafficStateRepository``; the prediction service implements
``CongestionPredictionService`` using only the operational feature manifest.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Any, Literal, Protocol

from pydantic import Field

from app.domains.base import (
    DomainInfo,
    Freshness,
    ProvisionalModel,
    RoadId,
    UnavailableService,
)

TRAFFIC_INFO = DomainInfo(
    name="traffic_conditions",
    title="Traffic conditions",
    dependency="requires the Phase 2B traffic state store and simulation service",
    features=("F02", "F16", "F21"),
    challenges=("C7",),
)
PREDICTION_INFO = DomainInfo(
    name="congestion_predictions",
    title="Congestion predictions",
    dependency="requires the Phase 2B prediction service",
    features=("F03", "F11", "F18"),
    challenges=("C1",),
)


class PredictionHorizon(IntEnum):
    MIN_5 = 5
    MIN_15 = 15
    MIN_30 = 30


class ObservationQuality(StrEnum):
    OK = "ok"
    MISSING = "missing"
    STALE = "stale"


class EdgeState(ProvisionalModel):
    """PROVISIONAL. Current state of one directed edge."""

    road_id: RoadId
    speed_kph: float | None = Field(default=None, ge=0)
    flow_vph: float | None = Field(default=None, ge=0)
    queue_veh: float | None = Field(default=None, ge=0)
    congestion_level: int | None = Field(default=None, ge=0, le=4)
    travel_time_s: float | None = Field(default=None, ge=0)
    incident: str | None = None
    closed: bool = False
    quality: ObservationQuality
    estimate_kph: float | None = Field(default=None, ge=0)
    estimate_source: Literal["history", "neighbours", "persistence"] | None = None
    observation_age_intervals: int | None = Field(default=None, ge=0)
    capacity_multiplier: float | None = Field(default=None, ge=0, le=1)


class TrafficSnapshot(Freshness):
    """PROVISIONAL. ``as_of`` / ``data_age_s`` / ``stale`` plus edge states."""

    edges: list[EdgeState]


class EdgePrediction(ProvisionalModel):
    """PROVISIONAL. Forecast for one edge and horizon."""

    road_id: RoadId
    horizon_min: PredictionHorizon
    predicted_speed_kph: float | None = Field(default=None, ge=0)
    lower_kph: float | None = Field(default=None, ge=0)
    upper_kph: float | None = Field(default=None, ge=0)
    predicted_congestion_level: int | None = Field(default=None, ge=0, le=4)
    model: str
    reliability: Literal["high", "medium", "low"]
    # Phase 2B (optional, backward compatible): degraded input / fallback flag, whether the interval bounds are
    # supported by measured coverage for this condition, and an out-of-distribution input flag
    degraded: bool | None = None
    uncertainty_reliable: bool | None = None
    ood: bool | None = None


class PredictionSet(Freshness):
    """PROVISIONAL."""

    horizon_min: PredictionHorizon
    predictions: list[EdgePrediction]


class TrafficStateRepository(Protocol):
    """Adapter over the in-memory state store (arrays indexed by ``sim_edge_index``)."""

    def latest(self, road_ids: list[str] | None) -> TrafficSnapshot: ...


class TrafficConditionsService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def get_current(self, road_ids: list[str] | None, include_missing: bool) -> TrafficSnapshot: ...


class CongestionPredictionService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def predict(self, horizon: PredictionHorizon, road_ids: list[str] | None) -> PredictionSet: ...


class UnavailableTrafficConditionsService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(TRAFFIC_INFO)

    def get_current(self, road_ids: list[str] | None, include_missing: bool) -> TrafficSnapshot:
        self._unavailable("get_current")


class UnavailableCongestionPredictionService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(PREDICTION_INFO)

    def predict(self, horizon: PredictionHorizon, road_ids: list[str] | None) -> PredictionSet:
        self._unavailable("predict")
