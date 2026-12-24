"""Replay broadcaster: one traffic / alerts / network_health push per new replay interval, all
labelled synthetic replay data, delivered to anonymous WebSocket subscribers."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.realtime.broadcaster import ReplayBroadcaster
from tests.helpers import token_configs

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    not (REPO / "datasets/synthetic/v2_1/historical_traffic.parquet").is_file(),
    reason="local-only traffic tables are not present")


class _Bus:
    def __init__(self) -> None:
        self.events = []

    async def publish(self, ev):
        self.events.append(ev)
        return 1


@pytest.fixture(scope="module")
def app_client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("bc")
    s = Settings(_env_file=None, environment="test", database_url=f"sqlite:///{(tmp / 'b.db').as_posix()}",
                 db_auto_migrate=True, log_level="ERROR", project_root=REPO, auth_tokens=token_configs(),
                 replay_speed=0.0, ws_broadcast_poll_s=0.2)
    with TestClient(create_app(s)) as c:
        yield c


def test_tick_publishes_once_per_interval(app_client):
    rt = app_client.app.state.container.runtime
    bus = _Bus()
    b = ReplayBroadcaster(rt, bus)
    assert asyncio.run(b.tick()) is True
    assert asyncio.run(b.tick()) is False  # frozen clock: same interval, nothing new
    types = [e.type for e in bus.events]
    assert types[0] == "traffic.updated" and "network_health.updated" in types
    t = bus.events[0].payload
    assert t["synthetic"] is True and t["time_basis"] == "replay"
    assert len(t["speed_kph"]) == len(t["congestion_level"]) == len(t["closed"]) == rt.ctx.n_edges
    if "alerts.updated" in types:
        a = next(e for e in bus.events if e.type == "alerts.updated").payload
        assert a["count"] == len(a["alerts"]) and set(a["added"]) == {x["alert_id"] for x in a["alerts"]}


def test_anonymous_subscriber_receives_traffic_push(app_client):
    with app_client.websocket_connect("/api/v1/ws") as ws:
        ws.receive_json()  # connection.ack
        ws.send_json({"type": "subscribe", "channels": ["traffic"]})
        got = None
        for _ in range(10):
            msg = ws.receive_json()
            if msg.get("type") == "subscription.ack":
                # force a new broadcast for this subscriber
                app_client.app.state.container.runtime.services.get("_broadcaster").last_interval = None
            if msg.get("type") == "traffic.updated":
                got = msg
                break
        assert got is not None and got["channel"] == "traffic" and got["payload"]["synthetic"] is True
