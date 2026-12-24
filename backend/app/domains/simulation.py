"""Scenarios and simulation control (F02, F10, F12, F14, F21).

Phase 2B: wrap the corrected engine (``scripts/generation/queue_model_v2.py``) in a
steppable simulation service with deterministic replay; scenarios come from
``datasets/scenarios/scenario_catalog.json`` via the dataset registry. Full-day runs must
be background jobs with progress, not blocking requests.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Protocol

from pydantic import Field

from app.core.timeutils import DhakaDatetime
from app.domains.base import DomainInfo, ProvisionalModel, UnavailableService

INFO = DomainInfo(
    name="scenarios_simulation",
    title="Scenarios and simulation",
    dependency="requires the Phase 2B simulation service and scenario catalog loader",
    features=("F02", "F10", "F12", "F14", "F21"),
    challenges=("C3", "C5"),
)


class SimulationState(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"


class ScenarioSummary(ProvisionalModel):
    """PROVISIONAL."""

    scenario_id: str
    title: str
    purpose: str | None = None
    strategies: list[str] = Field(default_factory=list)


class SimulationStartRequest(ProvisionalModel):
    """PROVISIONAL. Strategy identifiers are defined by Phase 2B."""

    scenario_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    seed: int = Field(default=42, ge=0)
    strategy: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    adoption: float = Field(default=0.5, ge=0, le=1)
    speed: int = Field(default=10, ge=1, le=600, description="Simulated seconds per wall second")


class SimulationStepRequest(ProvisionalModel):
    """PROVISIONAL."""

    intervals: int = Field(default=1, ge=1, le=288)


class SimulationStatus(ProvisionalModel):
    """PROVISIONAL."""

    run_id: str | None
    sim_time: DhakaDatetime | None
    state: SimulationState


class ScenarioRepository(Protocol):
    def list_all(self) -> list[ScenarioSummary]: ...
    def get(self, scenario_id: str) -> ScenarioSummary | None: ...


class SimulationService(Protocol):
    info: DomainInfo

    def status(self) -> Any: ...
    def list_scenarios(self) -> list[ScenarioSummary]: ...
    def current(self) -> SimulationStatus: ...
    def start(self, request: SimulationStartRequest, actor: str) -> SimulationStatus: ...
    def pause(self, actor: str) -> SimulationStatus: ...
    def reset(self, actor: str) -> SimulationStatus: ...
    def step(self, request: SimulationStepRequest, actor: str) -> SimulationStatus: ...


class UnavailableSimulationService(UnavailableService):
    def __init__(self) -> None:
        super().__init__(INFO)

    def list_scenarios(self) -> list[ScenarioSummary]:
        self._unavailable("list_scenarios")

    def current(self) -> SimulationStatus:
        self._unavailable("current")

    def start(self, request: SimulationStartRequest, actor: str) -> SimulationStatus:
        self._unavailable("start")

    def pause(self, actor: str) -> SimulationStatus:
        self._unavailable("pause")

    def reset(self, actor: str) -> SimulationStatus:
        self._unavailable("reset")

    def step(self, request: SimulationStepRequest, actor: str) -> SimulationStatus:
        self._unavailable("step")
