# Phase 2B integration guide

Phase 2B is **not authorised yet**. This guide says where each Phase 2B module plugs into
the Phase 2A foundation. Module boundaries follow `docs/architecture.md` §13.3 and the data
contracts of `docs/phase_2_handoff.md` (Phase 1.6 working tree).

## 1. How a service plugs in

1. Implement the domain `Protocol` from `app/domains/<module>.py` (methods, argument and return types are given there). Give the class an `info` attribute (reuse the module's `DomainInfo`), an `implementation` string, and `status()` returning `ServiceStatus.AVAILABLE` (or `DEGRADED` when running on a fallback).
2. Register it, replacing the placeholder: build the registry in the app factory (or pass `create_app(registry=...)`):

   ```python
   registry = build_default_registry()
   registry.register(MyTrafficService(state_store))    # same info.name replaces the placeholder
   app = create_app(settings, registry=registry)
   ```

   Long-lived resources (dataset tables, graph, model) are created in the lifespan; add a
   startup hook next to `_startup` in `app/main.py`.
3. Routers do not change. Endpoints already validate requests, enforce roles and map
   `ServiceNotImplementedError` to 501. Raise `AppError` for domain errors
   (`UNKNOWN_ROAD` 404, `OUT_OF_COVERAGE` 422, `CONFLICT` 409).
4. Freeze the provisional contract: once fields are bound to verified dataset columns, remove
   the provisional marker for that model (subclass `pydantic.BaseModel` with `extra="forbid"`
   instead of `ProvisionalModel`) and update `docs/api_specification.md`.
5. Add tests in `backend/tests/` (the 501 parametrised cases for that domain must then be moved to success cases).

## 2. Module checklist

| Phase 2B module (§13.3) | Implements | Registry name(s) | Endpoints served | Data (via `datasets/dataset_registry.json`, never hard-coded `v2_1`) |
|---|---|---|---|---|
| `data.loader` | `RoadNetworkRepository`, `TrafficStateRepository`, `ScenarioRepository` | — (repositories used by services) | readiness (dataset version + validation status) | registry, manifests; pass `columns=[...]`, read one row group per day |
| `graph` | `RoadNetworkService` | `road_network` | `GET /network`, `GET /network/roads/{road_id}` | `road_edges`, `road_nodes`, `turn_restrictions`, `intersection_movements` |
| `simulation` | `SimulationService`, `TrafficConditionsService` (state store) | `scenarios_simulation`, `traffic_conditions` | `/scenarios`, `/simulation/*`, `/traffic`; publishes WS `traffic` / `simulation` | `scenario_catalog.json`, V2.1 engine; full-day runs as background jobs |
| `prediction` | `CongestionPredictionService` | `congestion_predictions` | `/predictions` | operational features only (`operational_features.json`) |
| `routing` | `RoutingService`, `AlternativeRoutesService`, `NetworkOptimizationService` | `routes`, `alternative_routes`, `network_optimization` | `/routes`, `/routes/alternatives`, `/optimization/plans`; publishes WS `routes` | `candidate_paths`, `alternative_paths`; strategies A–F defined here |
| `alerts` | `AlertService` | `alerts` | `/alerts`; publishes WS `alerts` | `congestion_events` (evaluation) |
| `impact` | `NetworkImpactService` | `network_impact` | `/impact/diversions` | `diversion_scenarios`, `network_impact_pairs`, `road_dependencies` |
| `emergency` | `EmergencyService` | `emergency_requests` | `/emergency/requests*`; publishes WS `emergency` | hospitals (only `network_accessible`), `emergency_priority_pairs`; E1–E3 defined here |
| incidents | `IncidentService` + `IncidentRepository` | `incidents` | `/incidents*`; publishes WS `incidents`, `closures` | `incident_library` templates; new SQLite migration |
| analytics / experiments | `DemandAnalysisService`, `AnalyticsService`, `EvaluationService`, `ExperimentResultRepository` | `demand_analysis`, `analytics`, `evaluation_results` | `/demand`, `/analytics`, `/experiments*`, `/evaluation/results` | `od_demand`, `demand_zones`, result store; never placeholder numbers |

## 3. Database

* New tables only through Alembic: `../.venv/Scripts/python.exe -m alembic revision -m "add incidents"` (from `backend/`), then edit the generated file; keep `render_as_batch` (SQLite).
* Import new models in `app/db/models.py` (or a module imported by `migrations/env.py`) so autogenerate sees them. `tests/test_database.py::test_model_metadata_matches_migration` fails if models and migrations diverge.
* Use `DbSession` in endpoints or `Database.transaction()` in services. Use `AwareDateTime` for timestamps.
* Record admin/operator actions with `app.api.routes.system.record_audit` (incidents, simulation control, experiments).

## 4. Real-time events

* Publish with `await container.event_bus.publish(EventEnvelope(type="traffic.frame", channel=Channel.TRAFFIC, payload={...}))` from the event loop; from a worker thread use `anyio.from_thread.run(bus.publish, event)`.
* Keep `test=False` for real events; `infrastructure.test` stays reserved for verification.
* Frame size: the specification's compact arrays (~10 KB per frame). The default per-connection queue is 100 events; tune `TRANSITIQ_WS_SEND_QUEUE_SIZE`.
* Decide whether `emergency` needs authenticated subscriptions (browsers cannot set headers on WebSockets; use a first-message token, never a query-string token, because URLs are logged).
* Add `resync` handling to `ConnectionManager._handle_message` once a snapshot exists.

## 5. Observability

* Report real latencies for the `not_available` metrics in `app/core/metrics.py` (`FUTURE_METRICS`) once measured; remove an entry only when it is measured.
* Readiness: add dataset checks (version, validation status, checksum verification) to `run_readiness` in `app/api/routes/health.py`; set `TRANSITIQ_REQUIRE_DATASET_REGISTRY=true` once the backend cannot run without data.
* `GET /api/health` fields `network_loaded`, `model_loaded`, `simulation` must then report the loaded state.

## 6. Constraints carried over

* Never load all columns of `historical_traffic.parquet`; memory budget per `phase_2_handoff.md` §25.
* No simulator-only features as prediction inputs.
* Every synthetic number is labelled synthetic in payloads where the frontend needs it (e.g. `DemandSummary.synthetic`).
* Coverage checks (bounding box, 400 m snapping) belong to the routing service.
