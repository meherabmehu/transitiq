"""Incident service: store, status, templates, effects, audit, WebSocket events, routes."""

from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import Role
from app.core.errors import AppError
from app.core.security import Principal
from app.core.timeutils import now_dhaka
from app.domains.operations import IncidentCreate, IncidentUpdate
from app.services.incidents import IncidentServiceImpl
from tests.helpers import TOKENS, auth

REPO = Path(__file__).resolve().parents[2]
ROAD_A = "2320081764_2984706161_0"   # INC001 road
ROAD_B = "9734226782_12836355204_0"  # INC051 road (closure template)
ROAD_C = "6333909840_642586855_0"
OPERATOR = Principal("test-traffic_operator", Role.TRAFFIC_OPERATOR)


class FakeClock:
    n_intervals = 8640

    def __init__(self, interval: int = 1000) -> None:
        self.interval = interval

    def current_interval(self) -> int:
        return self.interval


def fake_ctx() -> SimpleNamespace:
    roads = [ROAD_A, ROAD_B, ROAD_C]
    return SimpleNamespace(sim_index={r: i for i, r in enumerate(roads)}, road_ids=roads,
                           n_edges=3, clock=FakeClock(), scenarios_dir=REPO / "datasets" / "scenarios")


@pytest.fixture
def service(client: TestClient) -> IncidentServiceImpl:
    container = client.app.state.container
    svc = IncidentServiceImpl(fake_ctx(), container.database, container.event_bus)
    container.services.register(svc)
    return svc


def _create(svc: IncidentServiceImpl, **kw):
    body = {"road_id": ROAD_A, "type": "minor_accident", "capacity_multiplier": 0.5,
            "duration_min": 30}
    body.update(kw)
    return svc.create(IncidentCreate(**body), OPERATOR)


def test_create_list_and_status(service: IncidentServiceImpl) -> None:
    active = _create(service)
    scheduled = _create(service, road_id=ROAD_C, start=now_dhaka() + timedelta(hours=1))
    assert active.status == "active" and scheduled.status == "scheduled"
    assert active.start.utcoffset() == timedelta(hours=6)
    assert active.severity == "medium" and active.closed is False
    items, total = service.list_incidents(10, 0, None)
    assert total == 2 and {i.incident_id for i in items} == {active.incident_id,
                                                             scheduled.incident_id}
    assert [i.incident_id for i in service.list_incidents(10, 0, "active")[0]] == \
        [active.incident_id]
    assert service.list_incidents(10, 0, "scheduled")[1] == 1
    page, total = service.list_incidents(1, 1, None)
    assert total == 2 and len(page) == 1


def test_unknown_road_is_404(service: IncidentServiceImpl) -> None:
    with pytest.raises(AppError) as excinfo:
        _create(service, road_id="1_2_0")
    assert excinfo.value.status_code == 404 and excinfo.value.code == "UNKNOWN_ROAD"


def test_missing_fields_without_template_is_422(service: IncidentServiceImpl) -> None:
    with pytest.raises(AppError) as excinfo:
        service.create(IncidentCreate(road_id=ROAD_A), OPERATOR)
    assert excinfo.value.status_code == 422
    assert set(excinfo.value.details["missing"]) == {"type", "capacity_multiplier",
                                                     "duration_min"}


def test_templates_fill_fields(service: IncidentServiceImpl) -> None:
    minor = service.create(IncidentCreate(template_id="INC001"), OPERATOR)
    assert (minor.road_id, minor.type, minor.capacity_multiplier, minor.duration_min,
            minor.speed_multiplier, minor.template_id) == (ROAD_A, "minor_accident", 0.55, 18,
                                                           0.8, "INC001")
    closure = service.create(IncidentCreate(template_id="INC051", duration_min=60), OPERATOR)
    assert closure.closed is True and closure.capacity_multiplier == 0.0
    assert closure.duration_min == 60 and closure.severity == "closure"
    with pytest.raises(AppError) as excinfo:
        service.create(IncidentCreate(template_id="INC096"), OPERATOR)  # network-wide rain
    assert excinfo.value.status_code == 422
    with pytest.raises(AppError) as excinfo:
        service.create(IncidentCreate(template_id="INC999"), OPERATOR)
    assert excinfo.value.status_code == 404


def test_active_effects_combine_and_clear(service: IncidentServiceImpl) -> None:
    first = _create(service, capacity_multiplier=0.6, speed_multiplier=0.9)
    second = _create(service, capacity_multiplier=0.4, speed_multiplier=0.95)
    closure = _create(service, road_id=ROAD_B, type="complete_road_closure",
                      capacity_multiplier=0.0)
    _create(service, road_id=ROAD_C, start=now_dhaka() + timedelta(hours=2))
    effects = service.active_effects()
    assert set(effects) == {ROAD_A, ROAD_B}
    assert effects[ROAD_A]["capacity_multiplier"] == 0.4
    assert effects[ROAD_A]["speed_multiplier"] == 0.9
    assert effects[ROAD_A]["closed"] is False
    assert sorted(effects[ROAD_A]["incident_ids"]) == sorted([first.incident_id,
                                                              second.incident_id])
    assert effects[ROAD_B] | {} == {"closed": True, "capacity_multiplier": 0.0,
                                    "speed_multiplier": 1.0, "incident_ids": [closure.incident_id],
                                    "sim_edge_index": 1}
    # look-ahead through the replay interval: +25 intervals = +125 min -> scheduled one active
    ahead = service.active_effects(at_interval=service.ctx.clock.interval + 25)
    assert ROAD_C in ahead and ROAD_A not in ahead  # 30-min incidents ended by then
    service.clear(first.incident_id, OPERATOR)
    assert service.active_effects()[ROAD_A]["incident_ids"] == [second.incident_id]
    cleared = service.get(first.incident_id)
    assert cleared.status == "cleared" and cleared.clear_reason == "operator"
    with pytest.raises(AppError) as excinfo:
        service.clear(first.incident_id, OPERATOR)
    assert excinfo.value.status_code == 409


def test_expired_incident_is_reported_cleared(service: IncidentServiceImpl) -> None:
    old = _create(service, start=now_dhaka() - timedelta(hours=2), duration_min=30)
    assert old.status == "cleared" and old.clear_reason == "expired"
    assert service.active_effects() == {}
    assert service.list_incidents(10, 0, "cleared")[1] == 1


def test_update_changes_effect_and_rejects_cleared(service: IncidentServiceImpl) -> None:
    inc = _create(service)
    updated = service.update(inc.incident_id, IncidentUpdate(capacity_multiplier=0.0,
                                                             duration_min=90), OPERATOR)
    assert updated.closed is True and updated.duration_min == 90
    assert service.active_effects()[ROAD_A]["closed"] is True
    service.clear(inc.incident_id, OPERATOR)
    with pytest.raises(AppError) as excinfo:
        service.update(inc.incident_id, IncidentUpdate(severity="high"), OPERATOR)
    assert excinfo.value.status_code == 409


def test_audit_rows(client: TestClient, service: IncidentServiceImpl) -> None:
    inc = _create(service)
    service.clear(inc.incident_id, OPERATOR)
    rows = client.get("/api/v1/system/audit-log", headers=auth("admin")).json()["items"]
    actions = [(r["action"], r["target"], r["actor"], r["role"]) for r in rows[:2]]
    assert ("incident.clear", inc.incident_id, OPERATOR.name, "traffic_operator") in actions
    assert ("incident.create", inc.incident_id, OPERATOR.name, "traffic_operator") in actions


def test_routes_create_list_clear_and_ws_events(client: TestClient,
                                                service: IncidentServiceImpl) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        assert ws.receive_json()["type"] == "connection.ack"
        ws.send_json({"type": "auth", "token": TOKENS["traffic_operator"]})
        assert ws.receive_json()["type"] == "auth.ack"
        ws.send_json({"type": "subscribe", "channels": ["incidents", "closures"]})
        assert ws.receive_json()["type"] == "subscription.ack"
        body = {"road_id": ROAD_B, "type": "road_closure", "capacity_multiplier": 0.0,
                "duration_min": 60}
        assert client.post("/api/v1/incidents", json=body).status_code == 401
        assert client.post("/api/v1/incidents", json=body,
                           headers=auth("emergency_operator")).status_code == 403
        created = client.post("/api/v1/incidents", json=body, headers=auth("traffic_operator"))
        assert created.status_code == 201, created.text
        incident = created.json()
        events = [ws.receive_json(), ws.receive_json()]
        listing = client.get("/api/v1/incidents?status=active").json()
        assert listing["pagination"]["total"] == 1 and listing["items"][0]["incident_id"] == \
            incident["incident_id"]
        unknown = client.post("/api/v1/incidents", json={**body, "road_id": "1_2_0"},
                              headers=auth("traffic_operator"))
        assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "UNKNOWN_ROAD"
        deleted = client.delete(f"/api/v1/incidents/{incident['incident_id']}",
                                headers=auth("traffic_operator"))
        assert deleted.status_code == 204
        events += [ws.receive_json(), ws.receive_json()]
    by_type = {e["type"]: e for e in events}
    assert set(by_type) == {"incident.created", "closure.updated", "incident.cleared"}
    assert by_type["incident.created"]["channel"] == "incidents"
    assert by_type["incident.created"]["payload"]["created_by"] == "test-traffic_operator"
    closure = [e for e in events if e["type"] == "closure.updated"]
    assert closure[0]["channel"] == "closures" and closure[0]["payload"]["closed"] is True
    assert closure[0]["payload"]["effect"]["closed"] is True
    assert closure[1]["payload"]["status"] == "cleared" and closure[1]["payload"]["effect"] is None
    assert "created_by" not in closure[0]["payload"]  # public channel: no actor


def test_effects_cache_is_invalidated(service: IncidentServiceImpl) -> None:
    assert service.active_effects() == {}
    _create(service)
    assert ROAD_A in service.active_effects()
    t0 = time.perf_counter()
    for _ in range(200):
        service.active_effects()
    assert time.perf_counter() - t0 < 1.0  # cached


def test_effects_cache_keeps_several_intervals(service: IncidentServiceImpl, monkeypatch) -> None:
    """One request asks for the current interval and the forecast horizons: alternating between
    them must not hit the database every time (the cache used to hold a single entry)."""
    _create(service)
    calls = {"n": 0}
    real = service.effects_at

    def counted(when):
        calls["n"] += 1
        return real(when)

    monkeypatch.setattr(service, "effects_at", counted)
    for _ in range(20):
        for horizon in (0, 1, 3, 6):
            service.active_effects(None if horizon == 0 else horizon)
    assert calls["n"] <= 8  # at most one query per distinct (interval, minute), not 80
    _create(service, road_id=ROAD_B)
    assert calls["n"] <= 8  # creating an incident clears the cache ...
    service.active_effects()
    assert calls["n"] <= 9  # ... and the next lookup queries again
