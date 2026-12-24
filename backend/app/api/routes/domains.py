"""Domain routers. Contracts are PROVISIONAL; every endpoint delegates to the service
registered for its domain. In Phase 2A those are placeholder services, so the endpoints
validate the request (and authorization) and then answer 501 ``NOT_IMPLEMENTED``.
No endpoint fabricates traffic data, predictions or routes.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.api.pagination import Page, PageParams
from app.core.container import service_dependency
from app.core.errors import error_responses
from app.core.security import (
    AdminPrincipal,
    EmergencyOperatorPrincipal,
    TrafficOperatorPrincipal,
)
from app.domains.analytics import (
    AnalyticsResult,
    DemandSummary,
    EvaluationResult,
    ExperimentCreate,
    ExperimentStatus,
)
from app.domains.base import parse_road_ids
from app.domains.network import NetworkFeatureCollection, NetworkScope, RoadSegment
from app.domains.operations import (
    AlertLevel,
    CongestionAlert,
    EmergencyRequestCreate,
    EmergencyResponse,
    Incident,
    IncidentCreate,
)
from app.domains.routing import (
    AlternativeRoutesRequest,
    DiversionImpactRequest,
    DiversionImpactResult,
    OptimizationPlan,
    OptimizationRequest,
    RouteRequest,
    RouteResponse,
)
from app.domains.simulation import (
    ScenarioSummary,
    SimulationStartRequest,
    SimulationStatus,
    SimulationStepRequest,
)
from app.domains.traffic import PredictionHorizon, PredictionSet, TrafficSnapshot

# Module-level accessors: stable objects that tests can put in app.dependency_overrides.
get_road_network_service = service_dependency("road_network")
get_traffic_service = service_dependency("traffic_conditions")
get_prediction_service = service_dependency("congestion_predictions")
get_routing_service = service_dependency("routes")
get_alternatives_service = service_dependency("alternative_routes")
get_optimization_service = service_dependency("network_optimization")
get_impact_service = service_dependency("network_impact")
get_demand_service = service_dependency("demand_analysis")
get_incident_service = service_dependency("incidents")
get_emergency_service = service_dependency("emergency_requests")
get_simulation_service = service_dependency("scenarios_simulation")
get_alert_service = service_dependency("alerts")
get_analytics_service = service_dependency("analytics")
get_evaluation_service = service_dependency("evaluation_results")

PUBLIC = error_responses(422, 429, 501)
PROTECTED = error_responses(401, 403, 422, 429, 501)

RoadIdPath = Annotated[str, Path(pattern=r"^\d{1,20}_\d{1,20}_\d{1,4}$", max_length=48)]
IdentifierPath = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
RoadIdsQuery = Annotated[
    str | None, Query(max_length=50_000, description="Comma-separated road_ids ({u}_{v}_{key})")
]

router = APIRouter()

# Road network ------------------------------------------------------------------------------
network_router = APIRouter(prefix="/network", tags=["road network (provisional)"])


@network_router.get("", response_model=NetworkFeatureCollection, responses=PUBLIC,
                    summary="Road network geometry (GeoJSON)")
def get_network(
    service: Annotated[Any, Depends(get_road_network_service)],
    scope: NetworkScope = NetworkScope.SIM,
) -> NetworkFeatureCollection:
    return service.get_network(scope)


@network_router.get("/roads/{road_id}", response_model=RoadSegment, responses=PUBLIC,
                    summary="One road segment")
def get_road(
    road_id: RoadIdPath, service: Annotated[Any, Depends(get_road_network_service)]
) -> RoadSegment:
    return service.get_road(road_id)


# Traffic conditions and predictions -------------------------------------------------------
traffic_router = APIRouter(tags=["traffic (provisional)"])


@traffic_router.get("/traffic", response_model=TrafficSnapshot, responses=PUBLIC,
                    summary="Current edge states")
def get_traffic(
    service: Annotated[Any, Depends(get_traffic_service)],
    road_ids: RoadIdsQuery = None,
    include_missing: bool = True,
) -> TrafficSnapshot:
    return service.get_current(parse_road_ids(road_ids), include_missing)


@traffic_router.get("/predictions", response_model=PredictionSet, responses=PUBLIC,
                    summary="Congestion predictions (+5/+15/+30 min)")
def get_predictions(
    horizon_min: PredictionHorizon,
    service: Annotated[Any, Depends(get_prediction_service)],
    road_ids: RoadIdsQuery = None,
) -> PredictionSet:
    return service.predict(horizon_min, parse_road_ids(road_ids))


# Routing family ----------------------------------------------------------------------------
routing_router = APIRouter(tags=["routing (provisional)"])


@routing_router.post("/routes", response_model=RouteResponse, responses=PUBLIC,
                     summary="Route recommendation")
def post_routes(
    body: RouteRequest, service: Annotated[Any, Depends(get_routing_service)]
) -> RouteResponse:
    return service.recommend(body)


@routing_router.post("/routes/alternatives", response_model=RouteResponse, responses=PUBLIC,
                     summary="Diverse alternative routes")
def post_alternatives(
    body: AlternativeRoutesRequest, service: Annotated[Any, Depends(get_alternatives_service)]
) -> RouteResponse:
    return service.alternatives(body)


@routing_router.post("/optimization/plans", response_model=OptimizationPlan,
                     responses=PROTECTED, summary="Network-level optimization plan")
def post_optimization(
    body: OptimizationRequest,
    _principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_optimization_service)],
) -> OptimizationPlan:
    return service.optimize(body)


@routing_router.post("/impact/diversions", response_model=DiversionImpactResult,
                     responses=PROTECTED, summary="Network impact of a diversion")
def post_diversion_impact(
    body: DiversionImpactRequest,
    _principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_impact_service)],
) -> DiversionImpactResult:
    return service.assess(body)


# Demand, analytics, evaluation -------------------------------------------------------------
analytics_router = APIRouter(tags=["analytics (provisional)"])


@analytics_router.get("/demand", response_model=DemandSummary, responses=PUBLIC,
                      summary="Demand patterns")
def get_demand(
    service: Annotated[Any, Depends(get_demand_service)],
    window: Annotated[str, Query(pattern="^(hour|day|week)$")] = "hour",
    zone_id: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_.-]{1,64}$")] = None,
) -> DemandSummary:
    return service.summary(window, zone_id)


@analytics_router.get("/analytics", response_model=AnalyticsResult, responses=PUBLIC,
                      summary="Run metrics")
def get_analytics(
    run_id: Annotated[str, Query(pattern=r"^[A-Za-z0-9_.-]{1,64}$")],
    service: Annotated[Any, Depends(get_analytics_service)],
    metrics: Annotated[str | None, Query(max_length=500)] = None,
    window: Annotated[str | None, Query(max_length=64)] = None,
) -> AnalyticsResult:
    names = [m.strip() for m in metrics.split(",") if m.strip()] if metrics else None
    return service.run_metrics(run_id, names, window)


@analytics_router.post("/experiments", response_model=ExperimentStatus,
                       status_code=status.HTTP_202_ACCEPTED, responses=PROTECTED,
                       summary="Queue an experiment (admin)")
def post_experiment(
    body: ExperimentCreate,
    principal: AdminPrincipal,
    service: Annotated[Any, Depends(get_evaluation_service)],
) -> ExperimentStatus:
    return service.submit(body, principal.name)


@analytics_router.get("/experiments/{experiment_id}", response_model=ExperimentStatus,
                      responses=PROTECTED, summary="Experiment status (admin)")
def get_experiment(
    experiment_id: IdentifierPath,
    _principal: AdminPrincipal,
    service: Annotated[Any, Depends(get_evaluation_service)],
) -> ExperimentStatus:
    return service.get(experiment_id)


@analytics_router.get("/evaluation/results", response_model=list[EvaluationResult],
                      responses=PUBLIC, summary="Measured evaluation results")
def get_evaluation_results(
    service: Annotated[Any, Depends(get_evaluation_service)],
    scenario_id: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_.-]{1,64}$")] = None,
    strategy: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_.-]{1,32}$")] = None,
) -> list[EvaluationResult]:
    return service.results(scenario_id, strategy)


# Incidents, emergency, alerts --------------------------------------------------------------
operations_router = APIRouter(tags=["operations (provisional)"])


@operations_router.get("/incidents", response_model=Page[Incident], responses=PUBLIC,
                       summary="Incidents (paginated)")
def list_incidents(
    page: PageParams,
    service: Annotated[Any, Depends(get_incident_service)],
    status_filter: Annotated[
        str | None, Query(alias="status", pattern="^(scheduled|active|cleared)$")
    ] = None,
) -> Page[Incident]:
    items, total = service.list_incidents(page.limit, page.offset, status_filter)
    return Page[Incident].build(items, page, total)


@operations_router.post("/incidents", response_model=Incident,
                        status_code=status.HTTP_201_CREATED, responses=PROTECTED,
                        summary="Create an incident or closure (traffic operator)")
def create_incident(
    body: IncidentCreate,
    principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_incident_service)],
) -> Incident:
    return service.create(body, principal.name)


@operations_router.delete("/incidents/{incident_id}", status_code=status.HTTP_204_NO_CONTENT,
                          responses=PROTECTED, summary="Clear an incident (traffic operator)")
def delete_incident(
    incident_id: IdentifierPath,
    principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_incident_service)],
) -> Response:
    service.clear(incident_id, principal.name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@operations_router.post("/emergency/requests", response_model=EmergencyResponse,
                        status_code=status.HTTP_201_CREATED, responses=PROTECTED,
                        summary="Submit an emergency routing request (emergency operator)")
def create_emergency_request(
    body: EmergencyRequestCreate,
    principal: EmergencyOperatorPrincipal,
    service: Annotated[Any, Depends(get_emergency_service)],
) -> EmergencyResponse:
    return service.submit(body, principal.name)


@operations_router.get("/emergency/requests/{request_id}", response_model=EmergencyResponse,
                       responses=PROTECTED, summary="Emergency request result (emergency operator)")
def get_emergency_request(
    request_id: IdentifierPath,
    _principal: EmergencyOperatorPrincipal,
    service: Annotated[Any, Depends(get_emergency_service)],
) -> EmergencyResponse:
    return service.get(request_id)


@operations_router.get("/alerts", response_model=list[CongestionAlert], responses=PUBLIC,
                       summary="Active congestion alerts")
def get_alerts(
    service: Annotated[Any, Depends(get_alert_service)],
    min_level: AlertLevel | None = None,
) -> list[CongestionAlert]:
    return service.active_alerts(min_level)


# Scenarios and simulation ------------------------------------------------------------------
simulation_router = APIRouter(tags=["simulation (provisional)"])


@simulation_router.get("/scenarios", response_model=list[ScenarioSummary], responses=PUBLIC,
                       summary="Scenario catalog")
def list_scenarios(
    service: Annotated[Any, Depends(get_simulation_service)],
) -> list[ScenarioSummary]:
    return service.list_scenarios()


@simulation_router.get("/simulation/status", response_model=SimulationStatus, responses=PUBLIC,
                       summary="Simulation state")
def simulation_status(
    service: Annotated[Any, Depends(get_simulation_service)],
) -> SimulationStatus:
    return service.current()


@simulation_router.post("/simulation/start", response_model=SimulationStatus,
                        responses=error_responses(401, 403, 404, 409, 422, 429, 501),
                        summary="Start a simulation run (admin)")
def simulation_start(
    body: SimulationStartRequest,
    principal: AdminPrincipal,
    service: Annotated[Any, Depends(get_simulation_service)],
) -> SimulationStatus:
    return service.start(body, principal.name)


@simulation_router.post("/simulation/pause", response_model=SimulationStatus,
                        responses=PROTECTED, summary="Pause the simulation (admin)")
def simulation_pause(
    principal: AdminPrincipal, service: Annotated[Any, Depends(get_simulation_service)]
) -> SimulationStatus:
    return service.pause(principal.name)


@simulation_router.post("/simulation/reset", response_model=SimulationStatus,
                        responses=PROTECTED, summary="Reset to the seed-defined state (admin)")
def simulation_reset(
    principal: AdminPrincipal, service: Annotated[Any, Depends(get_simulation_service)]
) -> SimulationStatus:
    return service.reset(principal.name)


@simulation_router.post("/simulation/step", response_model=SimulationStatus,
                        responses=PROTECTED, summary="Advance by N intervals (admin)")
def simulation_step(
    body: SimulationStepRequest,
    principal: AdminPrincipal,
    service: Annotated[Any, Depends(get_simulation_service)],
) -> SimulationStatus:
    return service.step(body, principal.name)


for _sub in (network_router, traffic_router, routing_router, analytics_router,
             operations_router, simulation_router):
    router.include_router(_sub)
