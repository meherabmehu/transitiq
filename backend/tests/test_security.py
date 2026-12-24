"""Authentication, role-based authorization, fail-closed behaviour and log redaction."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from app.core.config import Role, TokenConfig
from app.core.logging import JsonFormatter, RequestContextFilter, redact, redact_text
from app.core.security import TokenAuthenticator, hash_token
from tests.helpers import TOKENS, auth

INCIDENT = {"road_id": "1_2_0", "type": "minor_accident", "capacity_multiplier": 0.5,
            "duration_min": 30}


def test_missing_token_is_401_with_www_authenticate(client: TestClient) -> None:
    response = client.post("/api/v1/incidents", json=INCIDENT)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_invalid_token_is_401(client: TestClient) -> None:
    response = client.post("/api/v1/incidents", json=INCIDENT,
                           headers={"Authorization": "Bearer not-a-valid-token"})
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid bearer token."


def test_malformed_authorization_header_is_401(client: TestClient) -> None:
    response = client.post("/api/v1/incidents", json=INCIDENT,
                           headers={"Authorization": "Basic dXNlcjpwYXNz"})
    assert response.status_code == 401


def test_oversized_token_is_rejected(client: TestClient) -> None:
    response = client.post("/api/v1/incidents", json=INCIDENT,
                           headers={"Authorization": "Bearer " + "a" * 2000})
    assert response.status_code == 401


def test_wrong_role_is_403(client: TestClient) -> None:
    response = client.post("/api/v1/incidents", json=INCIDENT, headers=auth("emergency_operator"))
    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "FORBIDDEN"
    assert "traffic_operator" in error["details"]["required_roles"]


def test_operator_cannot_use_admin_endpoints(client: TestClient) -> None:
    response = client.post("/api/v1/simulation/pause", headers=auth("traffic_operator"))
    assert response.status_code == 403
    response = client.get("/api/v1/system/audit-log", headers=auth("emergency_operator"))
    assert response.status_code == 403


def test_correct_role_passes_authorization(client: TestClient) -> None:
    response = client.post("/api/v1/incidents", json=INCIDENT, headers=auth("traffic_operator"))
    assert response.status_code == 501  # authorized; the service itself is Phase 2B


def test_authentication_runs_before_body_validation(client: TestClient) -> None:
    response = client.post("/api/v1/incidents", json={"nonsense": True})
    assert response.status_code == 401


def test_public_read_endpoints_need_no_token(client: TestClient) -> None:
    assert client.get("/api/v1/system/services").status_code == 200


def test_no_tokens_configured_fails_closed(make_client: Callable[..., TestClient]) -> None:
    client = make_client(auth_tokens=[])
    for headers in ({}, auth("admin")):
        response = client.post("/api/v1/simulation/pause", headers=headers)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "AUTH_NOT_CONFIGURED"
    assert client.get("/api/v1/system/metrics").status_code == 401
    assert client.get("/api/v1/health/ready").json()["checks"]["authentication"]["status"] == \
        "not_configured"


def test_metrics_endpoint_requires_operator_or_admin(client: TestClient) -> None:
    assert client.get("/api/v1/system/metrics").status_code == 401
    assert client.get("/api/v1/system/metrics", headers=auth("emergency_operator")).status_code == 200
    assert client.get("/api/v1/system/metrics", headers=auth("admin")).status_code == 200


def test_authenticator_compares_digests() -> None:
    token = "a-sufficiently-long-random-token-value"
    authenticator = TokenAuthenticator(
        [TokenConfig(name="ops", role=Role.TRAFFIC_OPERATOR, sha256=hash_token(token))]
    )
    principal = authenticator.authenticate(token)
    assert principal is not None and principal.role is Role.TRAFFIC_OPERATOR
    assert authenticator.authenticate(token + "x") is None
    assert authenticator.authenticate("") is None
    assert TokenAuthenticator([]).configured is False


def test_redaction_of_sensitive_fields() -> None:
    data = {"Authorization": "Bearer abc", "nested": {"password": "p", "api_key": "k",
            "Cookie": "c", "client_secret": "s", "ok": "visible"}, "list": ["Bearer xyz.123"]}
    cleaned = redact(data)
    assert cleaned["Authorization"] == "[REDACTED]"
    assert cleaned["nested"]["password"] == "[REDACTED]"
    assert cleaned["nested"]["api_key"] == "[REDACTED]"
    assert cleaned["nested"]["Cookie"] == "[REDACTED]"
    assert cleaned["nested"]["client_secret"] == "[REDACTED]"
    assert cleaned["nested"]["ok"] == "visible"
    assert cleaned["list"] == ["Bearer [REDACTED]"]
    assert redact_text("url?token=abc123&x=1") == "url?token=[REDACTED]&x=1"


def test_json_log_lines_never_contain_tokens() -> None:
    record = logging.LogRecord("transitiq.test", logging.INFO, __file__, 1,
                               "header was Bearer %s", (TOKENS["admin"],), None)
    record.authorization = f"Bearer {TOKENS['admin']}"
    record.headers = {"cookie": "session=abc", "x-request-id": "r1"}
    RequestContextFilter().filter(record)
    line = JsonFormatter().format(record)
    assert TOKENS["admin"] not in line
    assert "session=abc" not in line
    parsed = json.loads(line)
    assert parsed["authorization"] == "[REDACTED]"
    assert parsed["headers"]["x-request-id"] == "r1"
    assert parsed["timestamp"].endswith("+06:00")


def test_request_logs_carry_request_id_and_no_token(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    import app.core.logging as app_logging

    app_logging.configure_logging("INFO", "json")
    client.post("/api/v1/incidents", json=INCIDENT,
                headers={**auth("traffic_operator"), "X-Request-ID": "trace-42"})
    output = capsys.readouterr().err
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    access = [line for line in lines if line["logger"] == "transitiq.access"]
    assert access and access[-1]["request_id"] == "trace-42"
    assert access[-1]["status"] == 501
    assert TOKENS["traffic_operator"] not in output


def test_session_reports_role_without_echoing_token(client: TestClient) -> None:
    anon = client.get("/api/v1/system/session")
    assert anon.status_code == 200
    assert anon.json()["authenticated"] is False and anon.json()["role"] == "public"
    for role in ("traffic_operator", "emergency_operator", "admin"):
        headers = auth(role)
        body = client.get("/api/v1/system/session", headers=headers).json()
        assert body["authenticated"] is True and body["role"] == role
        assert headers["Authorization"].split()[1] not in json.dumps(body)
    bad = client.get("/api/v1/system/session", headers={"Authorization": "Bearer not-a-real-token"})
    assert bad.status_code == 401
