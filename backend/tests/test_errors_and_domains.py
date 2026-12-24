"""Error envelope, request validation and 501 behaviour of unimplemented domains."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import auth


def _assert_envelope(response, status: int, code: str) -> dict:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    error = body["error"]
    assert set(error) == {"code", "message", "details", "request_id"}
    assert error["code"] == code
    assert error["request_id"] == response.headers["X-Request-ID"]
    return error


def test_unknown_route_returns_404_envelope(client: TestClient) -> None:
    _assert_envelope(client.get("/api/v1/does-not-exist"), 404, "NOT_FOUND")


def test_wrong_method_returns_405_envelope_with_allow_header(client: TestClient) -> None:
    response = client.delete("/api/v1/health/live")
    _assert_envelope(response, 405, "METHOD_NOT_ALLOWED")
    assert "GET" in response.headers["allow"]


def test_validation_error_envelope_does_not_echo_input(client: TestClient) -> None:
    body = {"origin": {"lat": 123.0, "lon": 90.36}, "destination": {"lat": 23.77, "lon": 90.40},
            "mode": "teleport", "session_id": "secret-value-should-not-echo-$$"}
    error = _assert_envelope(client.post("/api/v1/routes", json=body), 422, "VALIDATION_ERROR")
    locations = {tuple(item["loc"]) for item in error["details"]["errors"]}
    assert ("body", "origin", "lat") in locations
    assert ("body", "mode") in locations
    assert all(set(item) == {"loc", "msg", "type"} for item in error["details"]["errors"])
    assert "secret-value-should-not-echo" not in str(error)


def test_invalid_json_body_is_a_validation_error(client: TestClient) -> None:
    response = client.post("/api/v1/routes", content=b"{not json",
                           headers={"Content-Type": "application/json"})
    _assert_envelope(response, 422, "VALIDATION_ERROR")


def test_naive_timestamps_are_rejected(client: TestClient) -> None:
    body = {"origin": {"lat": 23.77, "lon": 90.36}, "destination": {"lat": 23.77, "lon": 90.40},
            "departure_time": "2026-09-02T08:30:00"}
    error = _assert_envelope(client.post("/api/v1/routes", json=body), 422, "VALIDATION_ERROR")
    assert error["details"]["errors"][0]["type"] == "timezone_aware"


def test_unknown_fields_are_rejected_by_provisional_contracts(client: TestClient) -> None:
    body = {"origin": {"lat": 23.77, "lon": 90.36}, "destination": {"lat": 23.77, "lon": 90.40},
            "unexpected": 1}
    _assert_envelope(client.post("/api/v1/routes", json=body), 422, "VALIDATION_ERROR")


@pytest.mark.parametrize(
    "path",
    ["/api/v1/network/roads/not-a-road-id", "/api/v1/traffic?road_ids=1_2_0,bad",
     "/api/v1/predictions?horizon_min=10", "/api/v1/predictions",
     "/api/v1/incidents?limit=0", "/api/v1/incidents?limit=101", "/api/v1/demand?window=year"],
)
def test_query_and_path_validation(client: TestClient, path: str) -> None:
    _assert_envelope(client.get(path), 422, "VALIDATION_ERROR")


def test_unhandled_exception_returns_safe_500(make_settings: Callable[..., Settings]) -> None:
    app = create_app(make_settings())

    @app.get("/api/v1/_test/boom")
    def boom() -> None:
        raise RuntimeError("internal detail C:/secret/path password=hunter2")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_test/boom")
        error = _assert_envelope(response, 500, "INTERNAL_ERROR")
        assert "secret" not in response.text and "hunter2" not in response.text
        assert "RuntimeError" not in response.text and "Traceback" not in response.text
        assert error["details"] == {}
        assert response.headers["X-Content-Type-Options"] == "nosniff"


PUBLIC_UNIMPLEMENTED = [
    ("get", "/api/v1/network", None, "road_network"),
    ("get", "/api/v1/network/roads/4926544729_9993222692_0", None, "road_network"),
    ("get", "/api/v1/traffic", None, "traffic_conditions"),
    ("get", "/api/v1/traffic?road_ids=1_2_0,3_4_1", None, "traffic_conditions"),
    ("get", "/api/v1/predictions?horizon_min=15", None, "congestion_predictions"),
    ("post", "/api/v1/routes", {"origin": {"lat": 23.7745, "lon": 90.3655},
                                "destination": {"lat": 23.7792, "lon": 90.4005},
                                "departure_time": "2026-09-02T08:30:00+06:00",
                                "mode": "balanced", "alternatives": 3}, "routes"),
    ("post", "/api/v1/routes/alternatives", {"origin": {"lat": 23.77, "lon": 90.36},
                                             "destination": {"lat": 23.78, "lon": 90.40}},
     "alternative_routes"),
    ("get", "/api/v1/demand", None, "demand_analysis"),
    ("get", "/api/v1/incidents", None, "incidents"),
    ("get", "/api/v1/alerts", None, "alerts"),
    ("get", "/api/v1/scenarios", None, "scenarios_simulation"),
    ("get", "/api/v1/simulation/status", None, "scenarios_simulation"),
    ("get", "/api/v1/analytics?run_id=run_0001", None, "analytics"),
    ("get", "/api/v1/evaluation/results", None, "evaluation_results"),
]

PROTECTED_UNIMPLEMENTED = [
    ("post", "/api/v1/optimization/plans", {}, "traffic_operator", "network_optimization"),
    ("post", "/api/v1/impact/diversions", {"source_road_id": "1_2_0", "diversion_pct": 30},
     "traffic_operator", "network_impact"),
    ("post", "/api/v1/incidents", {"road_id": "1_2_0", "type": "road_closure",
                                   "capacity_multiplier": 0, "duration_min": 45},
     "traffic_operator", "incidents"),
    ("delete", "/api/v1/incidents/INC-API-0003", None, "traffic_operator", "incidents"),
    ("post", "/api/v1/emergency/requests", {"origin": {"lat": 23.76, "lon": 90.39}},
     "emergency_operator", "emergency_requests"),
    ("get", "/api/v1/emergency/requests/REQ-1", None, "emergency_operator", "emergency_requests"),
    ("post", "/api/v1/simulation/start", {"scenario_id": "S04_road_accident", "strategy": "B"},
     "admin", "scenarios_simulation"),
    ("post", "/api/v1/simulation/pause", None, "admin", "scenarios_simulation"),
    ("post", "/api/v1/simulation/reset", None, "admin", "scenarios_simulation"),
    ("post", "/api/v1/simulation/step", {"intervals": 2}, "admin", "scenarios_simulation"),
    ("post", "/api/v1/experiments", {"scenarios": ["S02"], "strategies": ["B"], "seeds": [42]},
     "admin", "evaluation_results"),
    ("get", "/api/v1/experiments/exp_0002", None, "admin", "evaluation_results"),
]


def _call(client: TestClient, method: str, path: str, body: object, headers: dict | None = None):
    kwargs: dict = {"headers": headers or {}}
    if body is not None:
        kwargs["json"] = body
    return client.request(method.upper(), path, **kwargs)


@pytest.mark.parametrize(("method", "path", "body", "domain"), PUBLIC_UNIMPLEMENTED)
def test_public_domain_endpoints_return_501(client: TestClient, method: str, path: str,
                                            body: object, domain: str) -> None:
    error = _assert_envelope(_call(client, method, path, body), 501, "NOT_IMPLEMENTED")
    assert error["details"]["domain"] == domain
    assert error["details"]["phase"] == "2B"
    assert "Phase 2B" in error["details"]["dependency"]
    assert "Phase 2B" in error["message"]


@pytest.mark.parametrize(("method", "path", "body", "role", "domain"), PROTECTED_UNIMPLEMENTED)
def test_protected_domain_endpoints_return_501_after_authorization(
    client: TestClient, method: str, path: str, body: object, role: str, domain: str
) -> None:
    unauthenticated = _call(client, method, path, body)
    _assert_envelope(unauthenticated, 401, "UNAUTHORIZED")
    error = _assert_envelope(_call(client, method, path, body, auth(role)), 501, "NOT_IMPLEMENTED")
    assert error["details"]["domain"] == domain
    admin = _call(client, method, path, body, auth("admin"))
    assert admin.status_code == 501  # admin satisfies every role
