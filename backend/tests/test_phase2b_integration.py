"""Phase 2B integration through the HTTP API with the real runtime: operator incidents feed
routing, the audit records the operator's role, the new incident / simulation / impact routes
enforce their roles, and every data-backed domain has its real service registered."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.db.models import AdminAuditLog
from app.main import create_app
from tests.helpers import auth, token_configs

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not (REPO / "datasets/dataset_registry.json").is_file(),
                                reason="dataset registry not present")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    if not (REPO / "datasets/synthetic/v2_1/historical_traffic.parquet").is_file():
        pytest.skip("local-only traffic tables are not present")
    tmp = tmp_path_factory.mktemp("p2bi")
    s = Settings(_env_file=None, environment="test", database_url=f"sqlite:///{(tmp / 'i.db').as_posix()}",
                 db_auto_migrate=True, log_level="ERROR", project_root=REPO, auth_tokens=token_configs(),
                 replay_speed=0.0)
    with TestClient(create_app(s)) as c:
        yield c


@pytest.fixture(scope="module")
def trip(client):
    z = {f["id"]: f["geometry"]["coordinates"] for f in client.get("/api/v1/network/zones").json()["features"]}
    return {"origin": {"lat": z["Z01"][1], "lon": z["Z01"][0]},
            "destination": {"lat": z["Z12"][1], "lon": z["Z12"][0]}, "strategy": "B"}


def test_every_data_backed_domain_has_its_real_service(client):
    rt = client.app.state.container.runtime
    assert rt is not None and rt.errors == {}
    expected = {"road_network", "traffic_conditions", "routes", "alternative_routes", "network_optimization",
                "incidents", "congestion_predictions", "alerts", "scenarios_simulation", "emergency_requests",
                "network_impact", "demand_analysis", "analytics", "evaluation_results"}
    assert expected <= set(rt.services)
    assert all(not type(v).__name__.startswith("Unavailable") for v in rt.services.values())


def test_operator_closure_reroutes_and_is_audited_with_role(client, trip):
    before = client.post("/api/v1/routes", json={**trip, "session_id": "int-a"}).json()["routes"][0]
    road = before["road_ids"][len(before["road_ids"]) // 2]
    r = client.post("/api/v1/incidents", headers=auth("traffic_operator"),
                    json={"road_id": road, "type": "complete_road_closure", "capacity_multiplier": 0.0,
                          "duration_min": 30})
    assert r.status_code == 201, r.text
    inc = r.json()
    assert inc["closed"] is True and inc["status"] == "active"
    iid = inc["incident_id"]
    try:
        assert client.get(f"/api/v1/incidents/{iid}").json()["incident_id"] == iid
        upd = client.patch(f"/api/v1/incidents/{iid}", headers=auth("traffic_operator"),
                           json={"description": "both lanes blocked"})
        assert upd.status_code == 200 and upd.json()["description"] == "both lanes blocked"
        after = client.post("/api/v1/routes", json={**trip, "session_id": "int-b"}).json()["routes"][0]
        assert road not in after["road_ids"]
        assert after["legal"] is True
    finally:
        assert client.delete(f"/api/v1/incidents/{iid}", headers=auth("traffic_operator")).status_code == 204
    with client.app.state.container.database.session() as s:
        rows = s.execute(select(AdminAuditLog).where(AdminAuditLog.target == iid)).scalars().all()
    assert {r.action for r in rows} >= {"incident.create", "incident.update", "incident.clear"}
    assert {r.role for r in rows} == {"traffic_operator"}


@pytest.mark.parametrize("method,path,body,ok_role,bad_role", [
    ("patch", "/api/v1/incidents/abc", {"description": "x"}, "traffic_operator", None),
    ("post", "/api/v1/simulation/init", {"scenario_id": "S02"}, "admin", "traffic_operator"),
    ("post", "/api/v1/simulation/resume", None, "admin", "traffic_operator"),
    ("post", "/api/v1/simulation/stop", None, "admin", "emergency_operator"),
    ("get", "/api/v1/simulation/state", None, "traffic_operator", None),
    ("get", "/api/v1/simulation/runs", None, "emergency_operator", None),
    ("post", "/api/v1/impact/diversions", {"source_road_id": "1_2_0", "diversion_pct": 10}, "traffic_operator",
     "emergency_operator"),
    ("get", "/api/v1/impact/diversions", None, "traffic_operator", "emergency_operator"),
])
def test_new_routes_enforce_roles(client, method, path, body, ok_role, bad_role):
    kw = {"json": body} if body is not None else {}
    assert getattr(client, method)(path, **kw).status_code == 401
    if bad_role:
        assert getattr(client, method)(path, headers=auth(bad_role), **kw).status_code == 403
    assert getattr(client, method)(path, headers=auth(ok_role), **kw).status_code not in (401, 403, 501)


def test_impact_rejects_unknown_road_and_serves_pairs(client):
    r = client.post("/api/v1/impact/diversions", headers=auth("traffic_operator"),
                    json={"source_road_id": "1_2_0", "diversion_pct": 10})
    assert r.status_code == 404 and r.json()["error"]["code"] == "UNKNOWN_ROAD"
    assert client.get("/api/v1/impact/diversions/imp_000000000000",
                      headers=auth("traffic_operator")).status_code == 404
    p = client.get("/api/v1/impact/pairs")
    assert p.status_code in (200, 503)
    if p.status_code == 200:
        assert p.json()["synthetic"] is True and p.json()["result_type"] == "simulation"


def test_alert_acknowledge_requires_operator_and_known_alert(client):
    assert client.post("/api/v1/alerts/x:closed/acknowledge").status_code == 401
    r = client.post("/api/v1/alerts/nope:closed/acknowledge", headers=auth("traffic_operator"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "UNKNOWN_ALERT"
    alerts = client.get("/api/v1/alerts").json()
    if alerts:
        aid = alerts[0]["alert_id"]
        ok = client.post(f"/api/v1/alerts/{aid}/acknowledge", headers=auth("emergency_operator"))
        assert ok.status_code == 200 and ok.json()["acknowledged"] is True


def test_incidents_survive_a_restart_and_still_steer_routing(tmp_path, trip):
    db = (tmp_path / "restart.db").as_posix()

    def make():
        return Settings(_env_file=None, environment="test", database_url=f"sqlite:///{db}", db_auto_migrate=True,
                        log_level="ERROR", project_root=REPO, auth_tokens=token_configs(), replay_speed=0.0,
                        ws_broadcast_enabled=False)

    with TestClient(create_app(make())) as c1:
        road = c1.post("/api/v1/routes", json={**trip, "session_id": "rs1"}).json()["routes"][0]["road_ids"][3]
        iid = c1.post("/api/v1/incidents", headers=auth("traffic_operator"),
                      json={"road_id": road, "type": "complete_road_closure", "capacity_multiplier": 0.0,
                            "duration_min": 60}).json()["incident_id"]
    with TestClient(create_app(make())) as c2:  # second process start on the same database
        got = c2.get(f"/api/v1/incidents/{iid}").json()
        assert got["status"] == "active" and got["closed"] is True
        after = c2.post("/api/v1/routes", json={**trip, "session_id": "rs2"}).json()["routes"][0]
        assert road not in after["road_ids"]


def test_unmigrated_database_degrades_live_incidents_only(tmp_path, trip):
    s = Settings(_env_file=None, environment="test", database_url=f"sqlite:///{(tmp_path / 'nomig.db').as_posix()}",
                 db_auto_migrate=False, log_level="ERROR", project_root=REPO, auth_tokens=token_configs(),
                 replay_speed=0.0, ws_broadcast_enabled=False)
    with TestClient(create_app(s)) as c:
        assert c.get("/api/v1/health/ready").status_code == 503  # migrations missing: not ready
        assert c.get("/api/v1/traffic").status_code == 200       # but traffic and routing still work
        assert c.post("/api/v1/routes", json={**trip, "session_id": "nm"}).status_code == 200
        health = c.get("/api/v1/analytics/network-health").json()
        assert health["live_incidents_error"] and "incidents" in health["live_incidents_error"]
