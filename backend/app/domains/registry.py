"""Service registry: one service object per domain, with honest status reporting."""

from __future__ import annotations

from typing import Any

from app.domains import analytics, network, operations, routing, simulation, traffic
from app.domains.base import DomainService, ServiceStatus


class ServiceRegistry:
    def __init__(self, services: dict[str, DomainService] | None = None) -> None:
        self._services: dict[str, DomainService] = dict(services or {})

    def register(self, service: DomainService) -> None:
        self._services[service.info.name] = service

    def get(self, name: str) -> Any:
        try:
            return self._services[name]
        except KeyError:
            raise LookupError(f"no service registered for domain '{name}'") from None

    def names(self) -> list[str]:
        return list(self._services)

    def report(self) -> list[dict[str, Any]]:
        rows = []
        for name, service in self._services.items():
            try:
                status = ServiceStatus(service.status())
            except Exception:
                status = ServiceStatus.ERROR
            rows.append(
                {
                    "name": name,
                    "title": service.info.title,
                    "status": status.value,
                    "implementation": getattr(service, "implementation", type(service).__name__),
                    "dependency": service.info.dependency
                    if status is not ServiceStatus.AVAILABLE
                    else None,
                    "features": list(service.info.features),
                    "challenges": list(service.info.challenges),
                }
            )
        return rows


def default_services() -> list[DomainService]:
    """Phase 2A registers only placeholder services; Phase 2B swaps in implementations."""
    return [
        network.UnavailableRoadNetworkService(),
        traffic.UnavailableTrafficConditionsService(),
        traffic.UnavailableCongestionPredictionService(),
        routing.UnavailableRoutingService(),
        routing.UnavailableAlternativeRoutesService(),
        routing.UnavailableNetworkOptimizationService(),
        routing.UnavailableNetworkImpactService(),
        analytics.UnavailableDemandAnalysisService(),
        operations.UnavailableIncidentService(),
        operations.UnavailableEmergencyService(),
        simulation.UnavailableSimulationService(),
        operations.UnavailableAlertService(),
        analytics.UnavailableAnalyticsService(),
        analytics.UnavailableEvaluationService(),
    ]


def build_default_registry() -> ServiceRegistry:
    registry = ServiceRegistry()
    for service in default_services():
        registry.register(service)
    return registry
