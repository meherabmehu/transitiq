"""Application factory, lifespan, health/readiness and OpenAPI generation."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.database import Database
from app.main import create_app

EXPECTED_DOMAINS = {
    "road_network", "traffic_conditions", "congestion_predictions", "routes",
    "alternative_routes", "network_optimization", "network_impact", "demand_analysis",
    "incidents", "emergency_requests", "scenarios_simulation", "alerts", "analytics",
    "evaluation_results",
}


def test_factory_builds_app_with_container(make_settings: Callable[..., Settings]) -> None:
    app = create_app(make_settings())
    assert isinstance(app, FastAPI)
    container = app.state.container
    assert container.database is None  # engine is created at startup, not import time
    with TestClient(app):
        assert isinstance(container.database, Database)
        assert container.database.check_connection()["status"] == "ok"
    # shutdown disposed the engine; a new connection would open a fresh pool
    assert container.connections.active_count == 0


def test_liveness(client: TestClient) -> None:
    response = client.get("/api/v1/health/live")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == "0.2.0"
    assert body["environment"] == "test"
    assert body["timestamp"].endswith("+06:00")


def test_unversioned_health_alias_reports_real_component_state(client: TestClient) -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["network_loaded"] is False
    assert body["model_loaded"] is False
    assert body["simulation"] == "not_available"
    assert body["readiness_url"] == "/api/v1/health/ready"


def test_readiness_ok_after_migrations(client: TestClient) -> None:
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    checks = body["checks"]
    assert checks["database"]["status"] == "ok"
    assert checks["migrations"]["status"] == "up_to_date"
    assert checks["spatial"]["status"] == "not_applicable"
    assert checks["dataset_registry"]["status"] == "missing"
    assert checks["dataset_registry"]["loaded"] is False
    assert checks["authentication"]["status"] == "configured"
    services = {row["name"]: row for row in body["services"]}
    assert set(services) == EXPECTED_DOMAINS
    assert {row["status"] for row in services.values()} == {"not_implemented"}
    assert all("Phase 2B" in row["dependency"] for row in services.values())


def test_readiness_fails_when_migrations_missing(make_client: Callable[..., TestClient]) -> None:
    client = make_client(db_auto_migrate=False)
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["migrations"]["status"] == "not_initialized"
    assert response.json()["status"] == "not_ready"


def test_readiness_fails_when_database_unreachable(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    directory = tmp_path / "a_directory_not_a_db"
    directory.mkdir()
    client = make_client(database_url=f"sqlite:///{directory.as_posix()}", db_auto_migrate=False)
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    database = response.json()["checks"]["database"]
    assert database["status"] == "error"
    assert database["error"] == "OperationalError"
    assert str(directory) not in response.text and directory.as_posix() not in response.text


def test_dataset_registry_presence_is_reported(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    registry = tmp_path / "datasets" / "dataset_registry.json"
    registry.parent.mkdir(parents=True)
    registry.write_text("{}", encoding="utf-8")
    body = make_client().get("/api/v1/health/ready").json()
    assert body["checks"]["dataset_registry"]["status"] == "present"
    assert body["checks"]["dataset_registry"]["path"] == "datasets/dataset_registry.json"


def test_required_missing_registry_fails_startup(make_settings: Callable[..., Settings]) -> None:
    app = create_app(make_settings(require_dataset_registry=True))
    with pytest.raises(RuntimeError, match="dataset registry is required"):
        with TestClient(app):
            pass


def test_openapi_document_is_generated(client: TestClient) -> None:
    response = client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    paths = spec["paths"]
    for path in ["/api/health", "/api/v1/health/live", "/api/v1/health/ready", "/api/v1/traffic",
                 "/api/v1/routes", "/api/v1/predictions", "/api/v1/incidents",
                 "/api/v1/simulation/start", "/api/v1/system/test-events"]:
        assert path in paths, path
    assert "HTTPBearer" in spec["components"]["securitySchemes"]
    schemas = spec["components"]["schemas"]
    assert schemas["RouteRequest"]["x-contract-status"] == "provisional"
    assert "ErrorResponse" in schemas
    assert "501" in paths["/api/v1/traffic"]["get"]["responses"]
    assert client.get("/api/v1/docs").status_code == 200


def test_docs_and_openapi_disabled_in_production(make_client: Callable[..., TestClient]) -> None:
    client = make_client(environment="production", cors_origins=["https://ops.example"])
    assert client.get("/api/v1/docs").status_code == 404
    assert client.get("/api/v1/openapi.json").status_code == 404
    assert client.get("/api/v1/health/live").json()["environment"] == "production"
