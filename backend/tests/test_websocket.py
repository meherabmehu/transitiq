"""WebSocket lifecycle, subscriptions, test events, limits and shutdown."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.realtime.bus import EventBus
from app.realtime.events import Channel, EventEnvelope, make_test_event
from tests.helpers import auth


def _ack(ws) -> dict:
    message = ws.receive_json()
    assert message["type"] == "connection.ack"
    return message


def _subscribe(ws, *channels: str, action: str = "subscribe") -> dict:
    ws.send_json({"action": action, "channels": list(channels)})
    message = ws.receive_json()
    assert message["type"] == "subscription.ack", message
    return message


def _publish(client: TestClient, channel: str, message: str | None = None) -> dict:
    response = client.post("/api/v1/system/test-events", json={"channel": channel,
                                                               "message": message},
                           headers=auth("admin"))
    assert response.status_code == 202, response.text
    return response.json()


def test_connect_receives_ack_with_envelope(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        ack = _ack(ws)
    assert set(ack) == {"event_id", "type", "channel", "emitted_at", "payload", "test"}
    assert ack["channel"] is None and ack["test"] is False
    assert ack["emitted_at"].endswith("+06:00")
    assert ack["payload"]["subscribed"] == []
    assert set(ack["payload"]["available_channels"]) == {c.value for c in Channel}
    assert "Simulation frames are simulated" in ack["payload"]["notice"]
    assert ack["payload"]["principal"] == {"role": "public", "authenticated": False}


def test_subscribe_and_receive_labelled_test_event(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        assert _subscribe(ws, "traffic", "alerts")["payload"]["subscribed"] == ["alerts", "traffic"]
        result = _publish(client, "traffic", "hello")
        event = ws.receive_json()
    assert result["deliveries"] == 1 and result["subscribers"] == 1 and result["test"] is True
    assert event["type"] == "infrastructure.test"
    assert event["test"] is True
    assert event["channel"] == "traffic"
    assert event["event_id"] == result["event_id"]
    assert event["payload"]["message"] == "hello"
    assert "no traffic" in event["payload"]["notice"]
    audit = client.get("/api/v1/system/audit-log", headers=auth("admin")).json()["items"]
    assert audit[0]["action"] == "infrastructure.test_event"
    assert audit[0]["target"] == "traffic"
    assert audit[0]["details"]["event_id"] == result["event_id"]


def test_channel_endpoint_is_presubscribed_and_filters(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws/alerts") as ws:
        assert _ack(ws)["payload"]["subscribed"] == ["alerts"]
        assert _publish(client, "traffic")["deliveries"] == 0
        _publish(client, "alerts", "second")
        event = ws.receive_json()
    assert event["channel"] == "alerts" and event["payload"]["message"] == "second"


def test_unsubscribe_stops_delivery(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws/routes") as ws:
        _ack(ws)
        assert _subscribe(ws, "routes", action="unsubscribe")["payload"]["subscribed"] == []
        assert _publish(client, "routes")["deliveries"] == 0
        ws.send_json({"action": "ping"})
        assert ws.receive_json()["type"] == "pong"  # nothing else was queued before it


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"action": "subscribe", "channels": ["weather"]}, "UNKNOWN_CHANNEL"),
        ({"action": "subscribe", "channels": []}, "INVALID_MESSAGE"),
        ({"action": "dance"}, "UNKNOWN_ACTION"),
        ([1, 2], "INVALID_MESSAGE"),
    ],
)
def test_invalid_client_messages_get_error_events(client: TestClient, message, code: str) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_text(json.dumps(message))
        error = ws.receive_json()
    assert error["type"] == "error" and error["payload"]["code"] == code


def test_non_json_message_gets_error_event(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_text("not json")
        assert ws.receive_json()["payload"]["code"] == "INVALID_MESSAGE"


def test_heartbeat(make_client: Callable[..., TestClient]) -> None:
    client = make_client(ws_heartbeat_interval_s=0.05)
    with client.websocket_connect("/api/v1/ws") as ws:
        assert _ack(ws)["payload"]["heartbeat_interval_s"] == 0.05
        assert ws.receive_json()["type"] == "heartbeat"


def test_message_size_limit_closes_with_1009(make_client: Callable[..., TestClient]) -> None:
    client = make_client(ws_max_message_bytes=128)
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_text(json.dumps({"action": "ping", "pad": "x" * 200}))
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()
    assert excinfo.value.code == 1009


def test_binary_frames_are_refused(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        ws.send_bytes(b"\x00\x01")
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()
    assert excinfo.value.code == 1003


def test_max_connections(make_client: Callable[..., TestClient]) -> None:
    client = make_client(ws_max_connections=1)
    with client.websocket_connect("/api/v1/ws") as first:
        _ack(first)
        with client.websocket_connect("/api/v1/ws") as second:
            error = second.receive_json()
            assert error["type"] == "error"
            assert error["payload"]["code"] == "TOO_MANY_CONNECTIONS"
            with pytest.raises(WebSocketDisconnect) as excinfo:
                second.receive_json()
            assert excinfo.value.code == 1013
        assert client.app.state.container.connections.active_count == 1


def test_disallowed_origin_is_rejected(make_client: Callable[..., TestClient]) -> None:
    client = make_client(cors_origins=["http://localhost:5173"])
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect("/api/v1/ws", headers={"Origin": "http://evil.example"}):
            pass
    assert excinfo.value.code == 1008
    with client.websocket_connect("/api/v1/ws", headers={"Origin": "http://localhost:5173"}) as ws:
        _ack(ws)


def test_same_origin_page_is_allowed_without_listing_it(make_client: Callable[..., TestClient]) -> None:
    """The backend serving the built web app: Origin equals Host, so no CORS entry is needed."""
    client = make_client(cors_origins=["http://localhost:5173"])
    with client.websocket_connect("/api/v1/ws", headers={"Origin": "http://127.0.0.1:8900", "Host": "127.0.0.1:8900"}) as ws:
        assert _ack(ws)["type"] == "connection.ack"
    with pytest.raises(WebSocketDisconnect):  # a different site is still refused
        with client.websocket_connect("/api/v1/ws", headers={"Origin": "http://evil.example", "Host": "127.0.0.1:8900"}):
            pass


def test_unknown_channel_path_is_rejected(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect("/api/v1/ws/weather"):
            pass
    assert excinfo.value.code == 1008


def test_disconnect_releases_the_connection(client: TestClient) -> None:
    manager = client.app.state.container.connections
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        assert manager.active_count == 1
    for _ in range(50):
        if manager.active_count == 0:
            break
        client.portal.call(asyncio.sleep, 0.01)
    assert manager.active_count == 0


def test_shutdown_closes_connections_with_1001(client: TestClient) -> None:
    manager = client.app.state.container.connections
    with client.websocket_connect("/api/v1/ws") as ws:
        _ack(ws)
        closed = client.portal.call(manager.close_all)
        assert closed == 1
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()
    assert excinfo.value.code == 1001


def test_test_event_endpoint_requires_admin(client: TestClient) -> None:
    body = {"channel": "traffic"}
    assert client.post("/api/v1/system/test-events", json=body).status_code == 401
    assert client.post("/api/v1/system/test-events", json=body,
                       headers=auth("traffic_operator")).status_code == 403
    invalid = client.post("/api/v1/system/test-events", json={"channel": "weather"},
                          headers=auth("admin"))
    assert invalid.status_code == 422


def test_test_events_can_be_disabled(make_client: Callable[..., TestClient]) -> None:
    client = make_client(feature_test_events=False)
    response = client.post("/api/v1/system/test-events", json={"channel": "traffic"},
                           headers=auth("admin"))
    assert response.status_code == 404


def test_websocket_routes_absent_when_disabled(make_client: Callable[..., TestClient]) -> None:
    client = make_client(ws_enabled=False)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/ws"):
            pass


def test_event_bus_requires_a_channel() -> None:
    bus = EventBus()
    with pytest.raises(ValueError):
        asyncio.run(bus.publish(EventEnvelope(type="infrastructure.test")))
    received: list[EventEnvelope] = []

    async def subscriber(event: EventEnvelope) -> int:
        received.append(event)
        return 1

    unsubscribe = bus.subscribe(subscriber)
    assert asyncio.run(bus.publish(make_test_event(Channel.ROUTES))) == 1
    unsubscribe()
    assert asyncio.run(bus.publish(make_test_event(Channel.ROUTES))) == 0
    assert received[0].test is True and received[0].type == "infrastructure.test"
