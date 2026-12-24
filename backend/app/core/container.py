"""Dependency-injection container stored on ``app.state.container``.

Endpoints never reach into globals: they receive collaborators through FastAPI
``Depends`` accessors defined here, so tests can override any of them with
``app.dependency_overrides[accessor] = ...`` or by passing a custom container/registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Callable

from fastapi import Depends, Request

from app.core.config import Settings
from app.core.metrics import MetricsRegistry
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import TokenAuthenticator
from app.db.database import Database
from app.domains.registry import ServiceRegistry
from app.realtime.bus import EventBus
from app.realtime.manager import ConnectionManager


@dataclass
class ServiceContainer:
    settings: Settings
    database: Database
    services: ServiceRegistry
    event_bus: EventBus
    connections: ConnectionManager
    metrics: MetricsRegistry
    rate_limiter: SlidingWindowRateLimiter
    authenticator: TokenAuthenticator
    runtime: Any = None  # Phase 2B data runtime (app.services.runtime.Runtime) or None
    runtime_error: str | None = None


def get_container(request: Request) -> ServiceContainer:
    return request.app.state.container


ContainerDep = Annotated[ServiceContainer, Depends(get_container)]


def get_app_settings(container: ContainerDep) -> Settings:
    return container.settings


def get_metrics(container: ContainerDep) -> MetricsRegistry:
    return container.metrics


def get_event_bus(container: ContainerDep) -> EventBus:
    return container.event_bus


def get_connection_manager(container: ContainerDep) -> ConnectionManager:
    return container.connections


def get_service_registry(container: ContainerDep) -> ServiceRegistry:
    return container.services


def service_dependency(domain: str) -> Callable[..., Any]:
    """Build a ``Depends`` accessor for one domain service (override-friendly)."""

    def accessor(container: ContainerDep) -> Any:
        return container.services.get(domain)

    accessor.__name__ = f"get_{domain}_service"
    return accessor


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
MetricsDep = Annotated[MetricsRegistry, Depends(get_metrics)]
EventBusDep = Annotated[EventBus, Depends(get_event_bus)]
ConnectionManagerDep = Annotated[ConnectionManager, Depends(get_connection_manager)]
ServiceRegistryDep = Annotated[ServiceRegistry, Depends(get_service_registry)]
