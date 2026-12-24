"""Builds the Phase 2B runtime (dataset context, graph, state, engines) and registers the
real domain services in place of the Phase 2A placeholders.

Services are registered only when the dataset registry exists; otherwise the
placeholders stay (the API then answers 501 for data-backed domains, as in Phase 2A).
Optional services (prediction, alerts, incidents, simulation, analytics, emergency) are
registered independently so that one failing component degrades only its own domain.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.data.context import DatasetContext, load_context
from app.routing.graph import RoutingGraph
from app.services.routing import RoutingEngine
from app.services.state import TrafficState

logger = logging.getLogger("transitiq.runtime")


@dataclass
class Runtime:
    ctx: DatasetContext
    graph: RoutingGraph
    state: TrafficState
    engine: RoutingEngine
    services: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    timings_s: dict[str, float] = field(default_factory=dict)
    verification: dict[str, Any] | None = None


def _try(rt: Runtime, name: str, fn) -> Any:
    t0 = time.perf_counter()
    try:
        out = fn()
        rt.timings_s[name] = round(time.perf_counter() - t0, 3)
        return out
    except Exception as exc:  # noqa: BLE001 - one optional component must not stop the API
        rt.errors[name] = f"{type(exc).__name__}: {exc}"
        logger.warning("optional service unavailable", extra={"service": name, "error": rt.errors[name]})
        return None


def build_runtime(container: Any) -> Runtime | None:
    settings = container.settings
    if not settings.data_services_enabled or not settings.resolved_dataset_registry_path.is_file():
        return None
    t0 = time.perf_counter()
    ctx = load_context(settings)
    graph = RoutingGraph(ctx)
    incidents_holder: dict[str, Any] = {}

    def incident_effects(interval: int) -> dict:
        svc = incidents_holder.get("svc")
        return svc.active_effects(interval) if svc is not None and hasattr(svc, "active_effects") else {}

    state = TrafficState(ctx, graph.length_m, graph.tff_s, incident_effects)
    engine = RoutingEngine(ctx, graph, state)
    rt = Runtime(ctx, graph, state, engine)
    rt.timings_s["core"] = round(time.perf_counter() - t0, 3)

    if settings.dataset_verify_checksums:
        from app.data.validation import verify

        rt.verification = _try(rt, "dataset_verification", lambda: verify(ctx, checksums=True, full=False))

    from app.services.network import RoadNetworkServiceImpl
    from app.services.routing import (
        AlternativeRoutesServiceImpl,
        NetworkOptimizationServiceImpl,
        RoutingServiceImpl,
    )
    from app.services.traffic import TrafficConditionsServiceImpl

    reg = container.services
    for svc in (RoadNetworkServiceImpl(ctx, graph), TrafficConditionsServiceImpl(ctx, state),
                RoutingServiceImpl(engine), AlternativeRoutesServiceImpl(engine),
                NetworkOptimizationServiceImpl(engine)):
        reg.register(svc)
        rt.services[svc.info.name] = svc

    # Optional components (each in its own module; absent modules leave the placeholder).
    def incidents():
        from app.services.incidents import build_incident_service

        svc = build_incident_service(ctx, container.database, container.event_bus)
        incidents_holder["svc"] = svc
        return svc

    def prediction():
        from app.services.prediction import build_prediction_service

        svc = build_prediction_service(ctx)
        arrays = getattr(svc, "predict_arrays", None)
        if arrays is not None:
            engine.predictor = arrays
        return svc

    def alerts():
        from app.services.alerts import build_alert_service

        return build_alert_service(ctx, rt.services.get("congestion_predictions"))

    def simulation():
        from app.services.simulation import build_simulation_service

        return build_simulation_service(ctx, container.event_bus, rt.services.get("incidents"), settings)

    def emergency():
        from app.services.emergency import build_emergency_service

        return build_emergency_service(ctx, graph, engine)

    def analytics():
        from app.services.analytics import build_analytics_services

        return build_analytics_services(ctx, graph, rt)

    for name, fn in (("incidents", incidents), ("congestion_predictions", prediction), ("alerts", alerts),
                     ("scenarios_simulation", simulation), ("emergency_requests", emergency)):
        svc = _try(rt, name, fn)
        if svc is not None:
            reg.register(svc)
            rt.services[svc.info.name] = svc
    many = _try(rt, "analytics", analytics) or []
    for svc in many:
        reg.register(svc)
        rt.services[svc.info.name] = svc
    rt.timings_s["total"] = round(time.perf_counter() - t0, 3)
    return rt
