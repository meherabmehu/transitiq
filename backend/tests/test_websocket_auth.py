"""WebSocket authentication, channel authorization, schema validation, limits and cleanup."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.realtime import permissions
from app.realtime.events import Channel
from app.realtime.settings import RealtimeSettings
from tests.helpers import TOKENS, auth


def _ack(ws) -> dict:
    message = ws.receive_json()
    assert message["type"] == "connection.ack", message
    return message


def _auth(ws, role: str) -> dict:
    ws.send_json({"type": "auth", "token": TOKENS[role]})
    message = ws.receive_json()
    assert message["type"] == "auth.ack", message
    return message


def _realtime(client: TestClient, **values) -> None:
    client.app.state.container.connections.realtime = RealtimeSettings(**values)


def _closed_with(ws) -> tuple[list[dict], int]:
    received = []
    with pytest.raises(WebSocketDisconnect) as excinfo:
        while True:
            received.append(ws.receive_json())
    return received, excinfo.value.code


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage() + " " + json.dumps(record.__dict__, default=str))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def logs():
    handler = _Capture()
    target = logging.getLogger("transitiq.realtime")
    old_level = target.level
    target.addHandler(handler)
    target.setLevel(logging.DEBUG)
    yield handler
    target.removeHandler(handler)
    target.setLevel(old_level)


def _publish(client: TestClient, channel: str) -> dict:
    response = client.post("/api/v1/system/test-events", json={"channel": channel},
                           headers=auth("admin"))
    assert response.status_code == 202, response.text
    return response.json()


def test_every_channel_has_a_permission_rule() -> None:
    assert set(permissions.CHANNEL_ROLES) == set(Channel)
    assert permissions.required_roles(Channel.TRAFFIC) == []
    assert permissions.required_roles(Channel.EMERGENCY) == ["admin", "emergency_operator"]


def test_ack_advertises_permissions_and_auth_protocol(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        payload = _ack(ws)["payload"]
    assert payload["channel_permissions"]["incidents"] == ["admin", "emergency_operator",
                                                           "traffic_operator"]
    assert payload["auth"]["first_message_only"] is True
    assert payload["auth"]["message"]["type"] == "auth"


def test_anonymous_can_subscribe_public_channels(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_json({"type": "subscribe", "channels": ["traffic", "closures"]})
        assert ws.receive_json()["payload"]["subscribed"] == ["closures", "traffic"]


def test_unauthorized_subscription_is_refused_but_connection_stays(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_json({"type": "subscribe", "channels": ["traffic", "emergency"]})
        error = ws.receive_json()
        ack = ws.receive_json()
        assert _publish(client, "emergency")["deliveries"] == 0
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
    assert error["type"] == "error" and error["payload"]["code"] == "UNAUTHORIZED"
    assert error["payload"]["details"]["channels"] == {"emergency": ["admin",
                                                                     "emergency_operator"]}
    assert ack["payload"]["subscribed"] == ["traffic"]


def test_role_based_subscribe(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ack = _auth(ws, "traffic_operator")
        assert ack["payload"]["principal"]["role"] == "traffic_operator"
        assert "emergency" not in ack["payload"]["readable_channels"]
        ws.send_json({"type": "subscribe", "channels": ["incidents", "emergency"]})
        error = ws.receive_json()
        sub = ws.receive_json()
    assert error["payload"]["code"] == "FORBIDDEN"
    assert sub["payload"]["subscribed"] == ["incidents"]


def test_emergency_operator_receives_emergency_events(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws/emergency") as ws:
        ack = _ack(ws)
        assert ack["payload"]["subscribed"] == [] and ack["payload"]["pending_auth"] == ["emergency"]
        assert _auth(ws, "emergency_operator")["payload"]["subscribed"] == ["emergency"]
        result = _publish(client, "emergency")
        event = ws.receive_json()
    assert result["deliveries"] == 1 and event["channel"] == "emergency"


def test_admin_reads_every_channel(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ack = _auth(ws, "admin")
    assert set(ack["payload"]["readable_channels"]) == {c.value for c in Channel}


def test_invalid_token_closes_4401_without_echo(client: TestClient, logs: _Capture) -> None:
    bad = "not-a-real-token-" + "x" * 20
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_json({"type": "auth", "token": bad})
        received, code = _closed_with(ws)
    assert code == 4401
    assert received[-1]["payload"]["code"] == "UNAUTHORIZED"
    assert bad not in json.dumps(received)
    assert "websocket authentication failed" in logs.text
    assert bad not in logs.text
    assert client.app.state.container.connections.auth_failures == 1


def test_valid_token_is_never_logged(client: TestClient, logs: _Capture) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        _auth(ws, "admin")
    assert "websocket authenticated" in logs.text
    assert TOKENS["admin"] not in logs.text


def test_auth_not_configured_closes_4401(make_client: Callable[..., TestClient]) -> None:
    client = make_client(auth_tokens=[], environment="development")
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_json({"type": "auth", "token": "anything"})
        received, code = _closed_with(ws)
    assert code == 4401 and received[-1]["payload"]["code"] == "AUTH_NOT_CONFIGURED"


def test_auth_must_be_the_first_message(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        ws.send_json({"type": "auth", "token": TOKENS["admin"]})
        received, code = _closed_with(ws)
    assert code == 1008 and received[-1]["payload"]["code"] == "AUTH_WINDOW_CLOSED"


def test_auth_after_deadline_is_refused(client: TestClient) -> None:
    _realtime(client, ws_auth_timeout_s=0.05)
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        time.sleep(0.15)
        ws.send_json({"type": "auth", "token": TOKENS["admin"]})
        received, code = _closed_with(ws)
    assert code == 1008 and received[-1]["payload"]["code"] == "AUTH_WINDOW_CLOSED"


def test_protected_path_without_auth_times_out_4408(client: TestClient) -> None:
    _realtime(client, ws_auth_timeout_s=0.1)
    with client.websocket_connect("/api/v1/ws/simulation") as ws:
        _ack(ws)
        received, code = _closed_with(ws)
    assert code == 4408 and received[-1]["payload"]["code"] == "AUTH_TIMEOUT"


def test_protected_path_with_wrong_role_closes_4403(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws/emergency") as ws:
        _ack(ws)
        ws.send_json({"type": "auth", "token": TOKENS["traffic_operator"]})
        received, code = _closed_with(ws)
    assert code == 4403 and received[-1]["payload"]["code"] == "FORBIDDEN"


def test_session_expiry_closes_4401(client: TestClient) -> None:
    _realtime(client, ws_session_max_age_s=0.2)
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        _auth(ws, "traffic_operator")
        received, code = _closed_with(ws)
    assert code == 4401 and received[-1]["payload"]["code"] == "SESSION_EXPIRED"


def test_reauth_with_same_identity_refreshes_session(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        _auth(ws, "traffic_operator")
        assert _auth(ws, "traffic_operator")["payload"]["principal"]["name"] == \
            "test-traffic_operator"
        ws.send_json({"type": "auth", "token": TOKENS["admin"]})
        received, code = _closed_with(ws)
    assert code == 1008 and received[-1]["payload"]["code"] == "IDENTITY_CHANGE"


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"type": "auth"}, "INVALID_MESSAGE"),
        ({"type": "auth", "token": 12345}, "INVALID_MESSAGE"),
        ({"type": "subscribe", "channels": "traffic"}, "INVALID_MESSAGE"),
        ({"type": "subscribe", "channels": ["traffic"], "extra": 1}, "INVALID_MESSAGE"),
        ({"type": "ping", "token": "leak-me"}, "INVALID_MESSAGE"),
        ({"type": None}, "UNKNOWN_ACTION"),
        ({}, "UNKNOWN_ACTION"),
    ],
)
def test_malformed_messages(client: TestClient, message: dict, code: str) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_text(json.dumps(message))
        error = ws.receive_json()
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"  # connection survives
    assert error["type"] == "error" and error["payload"]["code"] == code
    assert "leak-me" not in json.dumps(error)


def test_message_rate_limit_closes_1008(client: TestClient) -> None:
    _realtime(client, ws_max_messages_per_minute=5)
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        for _ in range(6):
            ws.send_json({"type": "ping"})
        received, code = _closed_with(ws)
    assert code == 1008 and received[-1]["payload"]["code"] == "RATE_LIMITED"
    assert [m["type"] for m in received[:-1]] == ["pong"] * 5


def test_per_principal_connection_limit(client: TestClient) -> None:
    _realtime(client, ws_max_per_principal=1)
    with client.websocket_connect("/api/v1/ws") as first:
        _ack(first)
        _auth(first, "traffic_operator")
        with client.websocket_connect("/api/v1/ws") as second:
            _ack(second)
            second.send_json({"type": "auth", "token": TOKENS["traffic_operator"]})
            received, code = _closed_with(second)
        assert code == 1013 and received[-1]["payload"]["code"] == "TOO_MANY_CONNECTIONS"
        with client.websocket_connect("/api/v1/ws") as third:  # another identity is fine
            _ack(third)
            _auth(third, "admin")


def test_anonymous_per_ip_limit(client: TestClient) -> None:
    _realtime(client, ws_max_anonymous_per_ip=1)
    with client.websocket_connect("/api/v1/ws") as first:
        _ack(first)
        with client.websocket_connect("/api/v1/ws") as second:
            received, code = _closed_with(second)
    assert code == 1013 and received[0]["payload"]["code"] == "TOO_MANY_CONNECTIONS"


def test_idle_connection_is_cleaned_up_4408(make_client: Callable[..., TestClient]) -> None:
    client = make_client(ws_heartbeat_interval_s=0.05)
    _realtime(client, ws_idle_timeout_s=0.3)
    manager = client.app.state.container.connections
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        received, code = _closed_with(ws)
    assert code == 4408
    assert received[-1]["payload"]["code"] == "IDLE_TIMEOUT"
    assert any(m["type"] == "heartbeat" for m in received)
    assert received[0]["payload"]["reply_with"] == {"type": "ping"}
    for _ in range(50):
        if manager.active_count == 0:
            break
        time.sleep(0.02)
    assert manager.active_count == 0


def test_ping_keeps_connection_alive(make_client: Callable[..., TestClient]) -> None:
    client = make_client(ws_heartbeat_interval_s=0.05)
    _realtime(client, ws_idle_timeout_s=0.4)
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        deadline = time.monotonic() + 0.8
        while time.monotonic() < deadline:
            ws.send_json({"type": "ping"})
            time.sleep(0.1)
        ws.send_json({"type": "ping"})
        types = set()
        while "pong" not in types or len(types) < 2:
            types.add(ws.receive_json()["type"])
    assert {"pong", "heartbeat"} <= types


def test_disconnect_removes_subscriptions(client: TestClient) -> None:
    manager = client.app.state.container.connections
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        _auth(ws, "admin")
        ws.send_json({"type": "subscribe", "channels": ["incidents"]})
        ws.receive_json()
        assert manager.subscriber_count(Channel.INCIDENTS) == 1
    for _ in range(50):
        if manager.active_count == 0:
            break
        time.sleep(0.02)
    assert manager.subscriber_count(Channel.INCIDENTS) == 0
    assert _publish(client, "incidents")["deliveries"] == 0


def test_query_string_token_is_ignored(client: TestClient) -> None:
    with client.websocket_connect(f"/api/v1/ws/emergency?token={TOKENS['admin']}") as ws:
        ack = _ack(ws)
    assert ack["payload"]["subscribed"] == [] and ack["payload"]["principal"]["role"] == "public"
