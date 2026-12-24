"""Demand analysis (F15; C4), analytics (F20) and evaluation results (F12, F20; C8).

Analytics must never return placeholder numbers: until Phase 2B stores measured results,
these endpoints answer 501.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import Field

from app.core.timeutils import DhakaDatetime
from app.domains.base import DomainInfo, ProvisionalModel, UnavailableService

DEMAND_INFO = DomainInfo(
    name="demand_analysis",
    title="Demand analysis",
    dependency="requires the Phase 2B dataset loader (OD demand and demand zones)",
    features=("F15",),
    challenges=("C4",),
)
ANALYTICS_INFO = DomainInfo(
    name="analytics",
    title="Network analytics",
    dependency="requires the Phase 2B analytics service and stored simulation runs",
    features=("F20", "F23"),
    challenges=("C8",),
)
EVALUATION_INFO = DomainInfo(
    name="evaluation_results",
    title="Experiments and evaluation results",
    dependency="requires the Phase 2B experiment runner and result store",
    features=("F12", "F20"),
    challenges=("C3", "C8"),
)


class DemandSummary(ProvisionalModel):
    """PROVISIONAL."""

    window: str
    zones: list[dict[str, Any]]
    top_od_pairs: list[dict[str, Any]]
    synthetic: bool = True


class AnalyticsResult(ProvisionalModel):
    """PROVISIONAL."""

    run_id: str
    metrics: dict[str, Any]
    series: list[dict[str, Any]] = Field(default_factory=list)


class ExperimentCreate(ProvisionalModel):
    """PROVISIONAL (docs/api_specification.md POST /api/experiments)."""

    scenarios: list[str] = Field(min_length=1, max_length=20)
    strategies: list[str] = Field(min_length=1, max_length=10)
    seeds: list[int] = Field(min_length=1, max_length=20)
    adoption: list[float] = Field(default_factory=lambda: [1.0], min_length=1, max_length=10)


class ExperimentStatus(ProvisionalModel):
    """PROVISIONAL."""

    experiment_id: str
    status: Literal["queued", "running", "completed", "failed"]
    progress: float = Field(ge=0, le=1)
    submitted_at: DhakaDatetime
    results: list[dict[str, Any]] | None = None


class EvaluationResult(ProvisionalModel):
    """PROVISIONAL. One measured metric for a scenario/strategy over seeds."""

    scenario_id: str
    strategy: str
    metric: str
    mean: float
    sd: float
    n_seeds: int
    ci95: list[float]


class ExperimentResultRepository(Protocol):
    """SQLite + ``experiments/results`` store (Phase 2B creates its migration)."""

    def list_results(self, scenario_id: str | None, strategy: str | None) -> list[EvaluationResult]: ...


class DemandAnalysisService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def summary(self, window: str, zone_id: str | None) -> DemandSummary: ...


class AnalyticsService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def run_metrics(self, run_id: str, metrics: list[str] | None, window: str | None) -> AnalyticsResult: ...


class EvaluationService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def submit(self, request: ExperimentCreate, actor: str) -> ExperimentStatus: ...
    def get(self, experiment_id: str) -> ExperimentStatus: ...
    def results(self, scenario_id: str | None, strategy: str | None) -> list[EvaluationResult]: ...


class UnavailableDemandAnalysisService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(DEMAND_INFO)

    def summary(self, window: str, zone_id: str | None) -> DemandSummary:
        self._unavailable("summary")


class UnavailableAnalyticsService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(ANALYTICS_INFO)

    def run_metrics(self, run_id: str, metrics: list[str] | None, window: str | None) -> AnalyticsResult:
        self._unavailable("run_metrics")


class UnavailableEvaluationService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(EVALUATION_INFO)

    def submit(self, request: ExperimentCreate, actor: str) -> ExperimentStatus:
        self._unavailable("submit")

    def get(self, experiment_id: str) -> ExperimentStatus:
        self._unavailable("get")

    def results(self, scenario_id: str | None, strategy: str | None) -> list[EvaluationResult]:
        self._unavailable("results")
