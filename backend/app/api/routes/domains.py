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
    OperatorPrincipal,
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
    IncidentUpdate,
)
from app.domains.routing import (
    AlternativeRoutesRequest,
    RerouteRequest,
    RouteValidateRequest,
    DiversionImpactRequest,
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


def _op(service: Any, name: str) -> Any:
    """A service method, or 501 if the registered service (e.g. a placeholder) lacks it."""
    fn = getattr(service, name, None)
    if fn is None:
        from app.core.errors import ServiceNotImplementedError

        raise ServiceNotImplementedError(service.info.name, service.info.dependency, name)
    return fn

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


@network_router.get("/metadata", responses=PUBLIC, summary="Dataset and graph metadata")
def get_network_metadata(service: Annotated[Any, Depends(get_road_network_service)]) -> dict[str, Any]:
    return _op(service, "metadata")()


@network_router.get("/zones", responses=PUBLIC, summary="Synthetic demand zones (GeoJSON)")
def get_zones(service: Annotated[Any, Depends(get_road_network_service)]) -> dict[str, Any]:
    return _op(service, "zones")()


@network_router.get("/signals", responses=PUBLIC, summary="Signal approaches (assumed timings)")
def get_signals(service: Annotated[Any, Depends(get_road_network_service)]) -> dict[str, Any]:
    return _op(service, "signals")()


@network_router.get("/restrictions", responses=PUBLIC, summary="Road and turn restrictions (OSM)")
def get_restrictions(service: Annotated[Any, Depends(get_road_network_service)]) -> dict[str, Any]:
    return _op(service, "restrictions")()


@network_router.get("/facilities", responses=PUBLIC, summary="Hospitals or emergency facilities (GeoJSON)")
def get_facilities(
    service: Annotated[Any, Depends(get_road_network_service)],
    kind: Annotated[str, Query(pattern="^(hospitals|emergency)$")] = "hospitals",
    accessible_only: bool = False,
) -> dict[str, Any]:
    return _op(service, "facilities")(kind, accessible_only)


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


@traffic_router.get("/traffic/summary", responses=PUBLIC, summary="Network traffic summary")
def get_traffic_summary(service: Annotated[Any, Depends(get_traffic_service)]) -> dict[str, Any]:
    return _op(service, "summary")()


@traffic_router.get("/traffic/roads/{road_id}/history", responses=PUBLIC, summary="Road traffic history")
def get_traffic_history(
    road_id: RoadIdPath, service: Annotated[Any, Depends(get_traffic_service)],
    hours: Annotated[int, Query(ge=1, le=72)] = 6,
) -> dict[str, Any]:
    return _op(service, "history")(road_id, hours)


@traffic_router.get("/traffic/replay", responses=PUBLIC, summary="Replay clock (synthetic time)")
def get_replay_clock(service: Annotated[Any, Depends(get_traffic_service)]) -> dict[str, Any]:
    return _op(service, "replay_clock")()


@traffic_router.post("/traffic/replay", responses=PROTECTED, summary="Set the replay clock (admin)")
def set_replay_clock(
    principal: AdminPrincipal,
    service: Annotated[Any, Depends(get_traffic_service)],
    timestamp: Annotated[str, Query(max_length=40)],
    speed: Annotated[float | None, Query(ge=0, le=3600)] = None,
) -> dict[str, Any]:
    ctx = _op(service, "ctx")
    ctx.clock.set(ctx.interval_of(timestamp), speed)
    return _op(service, "replay_clock")()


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


@routing_router.post("/routes/compare", responses=PUBLIC, summary="Compare strategies A-F for one trip")
def post_compare(
    body: RouteRequest, service: Annotated[Any, Depends(get_routing_service)]
) -> dict[str, Any]:
    return _op(service, "compare")(body)


@routing_router.post("/routes/validate", responses=PUBLIC, summary="Check a route against hard constraints")
def post_validate(
    body: RouteValidateRequest, service: Annotated[Any, Depends(get_routing_service)]
) -> dict[str, Any]:
    return _op(service, "validate_route")(body.road_ids)


@routing_router.post("/routes/reroute", responses=PUBLIC, summary="Dynamic rerouting with hysteresis")
def post_reroute(
    body: RerouteRequest, service: Annotated[Any, Depends(get_routing_service)]
) -> dict[str, Any]:
    return _op(service, "reroute")(body.road_ids, body.position_index, body.session_id, body.strategy)


@routing_router.get("/routes/assignments", responses=PUBLIC, summary="Assignment ledger status")
def get_assignments(service: Annotated[Any, Depends(get_routing_service)]) -> dict[str, Any]:
    return _op(service, "engine").ledger.report()


@routing_router.patch("/routes/assignments/{assignment_id}", responses=PUBLIC,
                      summary="Accept or release a recommended route")
def patch_assignment(
    assignment_id: IdentifierPath,
    service: Annotated[Any, Depends(get_routing_service)],
    status_value: Annotated[str, Query(alias="status", pattern="^(accepted|released)$")],
) -> dict[str, Any]:
    a = _op(service, "engine").ledger.set_status(assignment_id, status_value)
    return {"assignment_id": a.assignment_id, "status": a.status, "strategy": a.strategy}


@routing_router.post("/optimization/plans", response_model=OptimizationPlan,
                     responses=PROTECTED, summary="Network-level optimization plan")
def post_optimization(
    body: OptimizationRequest,
    _principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_optimization_service)],
) -> OptimizationPlan:
    return service.optimize(body)


@routing_router.post("/impact/diversions", status_code=status.HTTP_202_ACCEPTED, responses=PROTECTED,
                     summary="Queue a diversion what-if (paired reference vs intervention simulation)")
def post_diversion_impact(
    body: DiversionImpactRequest,
    principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_impact_service)],
) -> dict[str, Any]:
    """Runs asynchronously (about a minute cold): poll ``GET /impact/diversions/{job_id}``."""
    return _op(service, "submit")(body, requested_by=principal.name)


@routing_router.get("/impact/diversions", responses=PROTECTED, summary="Diversion what-if jobs")
def list_diversion_impacts(
    _principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_impact_service)],
) -> list[dict[str, Any]]:
    return _op(service, "list_jobs")()


@routing_router.get("/impact/diversions/{job_id}", responses=PROTECTED, summary="A diversion what-if job")
def get_diversion_impact(
    job_id: Annotated[str, Path(pattern=r"^imp_[0-9a-f]{12}$")],
    _principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_impact_service)],
) -> dict[str, Any]:
    return _op(service, "get")(job_id)


@routing_router.get("/impact/pairs", responses=PUBLIC,
                    summary="Matched diversion pairs already simulated (70 pairs, synthetic)")
def get_impact_pairs(service: Annotated[Any, Depends(get_impact_service)]) -> dict[str, Any]:
    return _op(service, "pairs")()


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


@analytics_router.get("/demand/profile", responses=PUBLIC, summary="Time-of-day demand profile")
def get_demand_profile(
    service: Annotated[Any, Depends(get_demand_service)],
    zone_id: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_.-]{1,64}$")] = None,
) -> dict[str, Any]:
    return _op(service, "profile")(zone_id)


@analytics_router.get("/demand/od-matrix", responses=PUBLIC, summary="OD matrix (heatmap data)")
def get_od_matrix(
    service: Annotated[Any, Depends(get_demand_service)],
    window: Annotated[str, Query(pattern="^(hour|day|week)$")] = "hour",
) -> dict[str, Any]:
    return _op(service, "od_matrix")(window)


@analytics_router.get("/demand/events", responses=PUBLIC, summary="Synthetic demand events")
def get_demand_events(service: Annotated[Any, Depends(get_demand_service)]) -> dict[str, Any]:
    return _op(service, "events")()


@analytics_router.get("/demand/corridors", responses=PUBLIC, summary="Top demand corridors (synthetic OD)")
def get_demand_corridors(
    service: Annotated[Any, Depends(get_demand_service)],
    top: Annotated[int, Query(ge=1, le=200)] = 20,
) -> dict[str, Any]:
    return _op(service, "corridors")(top)


@analytics_router.get("/demand/directional", responses=PUBLIC,
                      summary="Directional demand per zone (AM / PM peak, all day)")
def get_demand_directional(service: Annotated[Any, Depends(get_demand_service)]) -> dict[str, Any]:
    return _op(service, "directional")()


@analytics_router.get("/analytics/utilization", responses=PUBLIC,
                      summary="Demand vs capacity per road (observed flow / effective capacity)")
def get_utilization(
    service: Annotated[Any, Depends(get_analytics_service)],
    interval: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=517)] = 20,
) -> dict[str, Any]:
    return _op(service, "utilization")(interval, limit)


@analytics_router.get("/analytics/incident-impact", responses=PUBLIC,
                      summary="Speed impact of the synthetic dataset incidents")
def get_incident_impact(service: Annotated[Any, Depends(get_analytics_service)]) -> dict[str, Any]:
    return _op(service, "incident_impact")()


@analytics_router.get("/evaluation/compare", responses=PUBLIC,
                      summary="Strategy x scenario matrix of one stored metric")
def get_evaluation_compare(
    service: Annotated[Any, Depends(get_evaluation_service)],
    metric: Annotated[str, Query(pattern=r"^[A-Za-z0-9_.]{1,64}$")] = "tstt_veh_h",
    scenario_ids: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_,]{1,200}$")] = None,
) -> dict[str, Any]:
    ids = [x for x in scenario_ids.split(",") if x] if scenario_ids else None
    return _op(service, "compare")(metric, ids)


EXPORTS = {
    "demand_profile": ("demand", lambda s: [{"day_type": k, **r} for k, v in s.profile()["profiles"].items() for r in v]),
    "demand_corridors": ("demand", lambda s: s.corridors(200)["corridors"]),
    "demand_directional": ("demand", lambda s: s.directional()["zones"]),
    "bottlenecks": ("analytics", lambda s: s.bottlenecks(limit=517)["bottlenecks"]),
    "utilization": ("analytics", lambda s: s.utilization(limit=517)["hotspots"]),
    "incident_impact": ("analytics", lambda s: s.incident_impact()["incidents"]),
    "evaluation_summary": ("evaluation", lambda s: [r.model_dump() for r in s.results(None, None)]),
}


@analytics_router.get("/analytics/export/{name}.csv", responses=PUBLIC, summary="CSV export of an analytics table",
                      response_class=Response)
def export_analytics_csv(
    name: Annotated[str, Path(pattern="^(" + "|".join(EXPORTS) + ")$")],
    demand: Annotated[Any, Depends(get_demand_service)],
    analytics: Annotated[Any, Depends(get_analytics_service)],
    evaluation: Annotated[Any, Depends(get_evaluation_service)],
) -> Response:
    import csv
    import io

    kind, fn = EXPORTS[name]
    svc = {"demand": demand, "analytics": analytics, "evaluation": evaluation}[kind]
    _op(svc, "status")
    if type(svc).__name__.startswith("Unavailable"):
        _op(svc, "__export__")  # placeholder service: 501
    rows = fn(svc)
    buf = io.StringIO()
    if rows:
        cols = list(dict.fromkeys(k for r in rows for k in r))
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: (";".join(map(str, v)) if isinstance(v, list) else v) for k, v in r.items()})
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="transitiq_{name}_synthetic.csv"'})


@analytics_router.get("/analytics/congestion", responses=PUBLIC, summary="Congestion event analytics")
def get_congestion_analytics(service: Annotated[Any, Depends(get_analytics_service)]) -> dict[str, Any]:
    return _op(service, "congestion")()


@analytics_router.get("/analytics/bottlenecks", responses=PUBLIC, summary="Network bottlenecks")
def get_bottlenecks(
    service: Annotated[Any, Depends(get_analytics_service)],
    period: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_.-]{1,32}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    return _op(service, "bottlenecks")(period, limit)


@analytics_router.get("/analytics/network-health", responses=PUBLIC, summary="Network and service health")
def get_network_health(service: Annotated[Any, Depends(get_analytics_service)]) -> dict[str, Any]:
    return _op(service, "network_health")()


@analytics_router.get("/evaluation/artifacts", responses=PUBLIC, summary="Stored result files")
def get_artifacts(service: Annotated[Any, Depends(get_evaluation_service)]) -> dict[str, Any]:
    return _op(service, "artifacts")()


@analytics_router.get("/evaluation/artifacts/{folder}/{name}", responses=PUBLIC,
                      summary="One stored result file (JSON; CSV results are returned as JSON rows)")
def get_artifact(
    folder: Annotated[str, Path(pattern="^(experiments|hardening|engineering|ml)$")],
    name: Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,100}\.(json|csv)$")],
    service: Annotated[Any, Depends(get_evaluation_service)],
) -> Any:
    return _op(service, "artifact")(folder, name)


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
    return service.create(body, principal)


@operations_router.delete("/incidents/{incident_id}", status_code=status.HTTP_204_NO_CONTENT,
                          responses=PROTECTED, summary="Clear an incident (traffic operator)")
def delete_incident(
    incident_id: IdentifierPath,
    principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_incident_service)],
) -> Response:
    service.clear(incident_id, principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@operations_router.get("/incidents/{incident_id}", response_model=Incident, responses=PUBLIC,
                       summary="One incident")
def get_incident(
    incident_id: IdentifierPath,
    service: Annotated[Any, Depends(get_incident_service)],
) -> Incident:
    return _op(service, "get")(incident_id)


@operations_router.patch("/incidents/{incident_id}", response_model=Incident, responses=PROTECTED,
                         summary="Update an incident (traffic operator)")
def update_incident(
    incident_id: IdentifierPath,
    body: IncidentUpdate,
    principal: TrafficOperatorPrincipal,
    service: Annotated[Any, Depends(get_incident_service)],
) -> Incident:
    return _op(service, "update")(incident_id, body, principal)


@operations_router.post("/emergency/requests", response_model=EmergencyResponse,
                        status_code=status.HTTP_201_CREATED, responses=PROTECTED,
                        summary="Submit an emergency routing request (emergency operator)")
def create_emergency_request(
    body: EmergencyRequestCreate,
    principal: EmergencyOperatorPrincipal,
    service: Annotated[Any, Depends(get_emergency_service)],
) -> EmergencyResponse:
    return service.submit(body, principal.name)


@operations_router.get("/emergency/facilities", responses=PUBLIC,
                       summary="Nearest reachable network-accessible hospitals")
def get_emergency_facilities(
    service: Annotated[Any, Depends(get_emergency_service)],
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
    limit: Annotated[int, Query(ge=1, le=12)] = 5,
) -> dict[str, Any]:
    return _op(service, "facilities")(lat, lon, limit)


@operations_router.get("/emergency/dataset", responses=PUBLIC,
                       summary="Synthetic emergency request set (reachability counts)")
def get_emergency_dataset(service: Annotated[Any, Depends(get_emergency_service)]) -> dict[str, Any]:
    return _op(service, "dataset_summary")()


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


@operations_router.post("/alerts/{alert_id}/acknowledge", response_model=CongestionAlert, responses=PROTECTED,
                        summary="Acknowledge an active alert (operator)")
def acknowledge_alert(
    alert_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")],
    principal: OperatorPrincipal,
    service: Annotated[Any, Depends(get_alert_service)],
) -> CongestionAlert:
    return _op(service, "acknowledge")(alert_id, principal.name)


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


@simulation_router.post("/simulation/init", response_model=SimulationStatus,
                        responses=error_responses(401, 403, 404, 409, 422, 429, 501),
                        summary="Initialise a run without starting it (admin)")
def simulation_init(
    body: SimulationStartRequest,
    principal: AdminPrincipal,
    service: Annotated[Any, Depends(get_simulation_service)],
) -> SimulationStatus:
    return _op(service, "initialize")(body, principal.name)


@simulation_router.post("/simulation/resume", response_model=SimulationStatus,
                        responses=PROTECTED, summary="Resume a paused run (admin)")
def simulation_resume(
    principal: AdminPrincipal, service: Annotated[Any, Depends(get_simulation_service)]
) -> SimulationStatus:
    return _op(service, "resume")(principal.name)


@simulation_router.post("/simulation/stop", response_model=SimulationStatus,
                        responses=PROTECTED, summary="Stop the run and save its result (admin)")
def simulation_stop(
    principal: AdminPrincipal, service: Annotated[Any, Depends(get_simulation_service)]
) -> SimulationStatus:
    return _op(service, "stop")(principal.name)


@simulation_router.get("/simulation/state", responses=PROTECTED,
                       summary="Current simulated per-road state (operator)")
def simulation_state(
    _principal: OperatorPrincipal, service: Annotated[Any, Depends(get_simulation_service)]
) -> dict[str, Any]:
    return _op(service, "state")()


@simulation_router.get("/simulation/runs", responses=PROTECTED, summary="Saved simulation runs (operator)")
def simulation_runs(
    _principal: OperatorPrincipal, service: Annotated[Any, Depends(get_simulation_service)]
) -> list[dict[str, Any]]:
    return _op(service, "list_runs")()


@simulation_router.get("/simulation/runs/{run_id}", responses=PROTECTED,
                       summary="One saved simulation run (operator)")
def simulation_run(
    run_id: IdentifierPath,
    _principal: OperatorPrincipal,
    service: Annotated[Any, Depends(get_simulation_service)],
) -> dict[str, Any]:
    return _op(service, "run_result")(run_id)


for _sub in (network_router, traffic_router, routing_router, analytics_router,
             operations_router, simulation_router):
    router.include_router(_sub)
