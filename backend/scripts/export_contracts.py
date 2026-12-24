"""Export the OpenAPI specification and real example responses for the frontend guide.

Boots the application in-process against the repository datasets, calls every endpoint
used by the eight frontend pages with operator/admin test tokens, and writes trimmed real
responses (lists cut to a few items, coordinates kept) to
``docs/frontend_integration/examples/``. Nothing is hand-written: an endpoint that fails
is recorded with its real status and error body.

Run from ``backend/``: ``../.venv/Scripts/python.exe scripts/export_contracts.py``
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, TokenConfig
from app.core.security import hash_token
from app.main import create_app

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "docs" / "frontend_integration"


def trim(x, depth=0):
    if isinstance(x, list):
        head = [trim(v, depth + 1) for v in x[:3]]
        if len(x) > 3:
            head.append(f"... {len(x) - 3} more items")
        return head
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k == "coordinates" and isinstance(v, list) and len(v) > 6:
                out[k] = v[:4] + [f"... {len(v) - 4} more points"]
            else:
                out[k] = trim(v, depth + 1)
        return out
    return x


def main() -> None:
    tokens = {r: secrets.token_urlsafe(24) for r in ("admin", "traffic_operator", "emergency_operator")}
    cfgs = [TokenConfig(name=f"export-{r}", role=r, sha256=hash_token(t)) for r, t in tokens.items()]
    tmp = REPO / "backend" / "var"
    tmp.mkdir(exist_ok=True)
    s = Settings(_env_file=None, environment="test", database_url=f"sqlite:///{(tmp / 'export.db').as_posix()}",
                 db_auto_migrate=True, log_level="ERROR", project_root=REPO, auth_tokens=cfgs, replay_speed=0.0)
    h = {r: {"Authorization": f"Bearer {t}"} for r, t in tokens.items()}
    (OUT / "examples").mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(s)) as c:
        spec = c.get("/api/v1/openapi.json").json()
        (OUT / "openapi.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
        zones = c.get("/api/v1/network/zones").json()["features"]
        p = {f["id"]: {"lat": f["geometry"]["coordinates"][1], "lon": f["geometry"]["coordinates"][0]} for f in zones}
        trip = {"origin": p["Z01"], "destination": p["Z12"]}
        road = c.get("/api/v1/network").json()["features"][40]["id"]
        calls = [
            ("health_ready", "GET", "/api/v1/health/ready", None, None),
            ("system_services", "GET", "/api/v1/system/services", None, None),
            ("network_sim", "GET", "/api/v1/network?scope=sim", None, None),
            ("network_metadata", "GET", "/api/v1/network/metadata", None, None),
            ("network_road", "GET", f"/api/v1/network/roads/{road}", None, None),
            ("network_zones", "GET", "/api/v1/network/zones", None, None),
            ("network_signals", "GET", "/api/v1/network/signals", None, None),
            ("network_facilities", "GET", "/api/v1/network/facilities?accessible_only=true", None, None),
            ("traffic", "GET", "/api/v1/traffic", None, None),
            ("traffic_summary", "GET", "/api/v1/traffic/summary", None, None),
            ("traffic_history", "GET", f"/api/v1/traffic/roads/{road}/history?hours=1", None, None),
            ("traffic_replay", "GET", "/api/v1/traffic/replay", None, None),
            ("predictions_15", "GET", "/api/v1/predictions?horizon_min=15", None, None),
            ("alerts", "GET", "/api/v1/alerts", None, None),
            ("routes_cooperative", "POST", "/api/v1/routes", {**trip, "mode": "cooperative", "alternatives": 3}, None),
            ("routes_compare", "POST", "/api/v1/routes/compare", {**trip}, None),
            ("routes_alternatives", "POST", "/api/v1/routes/alternatives", {**trip, "max_alternatives": 4}, None),
            ("routes_out_of_coverage", "POST", "/api/v1/routes", {"origin": {"lat": 23.95, "lon": 90.2}, "destination": p["Z12"]}, None),
            ("routes_assignments", "GET", "/api/v1/routes/assignments", None, None),
            ("optimization_plan", "POST", "/api/v1/optimization/plans", {"window_min": 15, "max_od_pairs": 5}, "traffic_operator"),
            ("impact_diversion", "POST", "/api/v1/impact/diversions", {"source_road_id": road, "diversion_pct": 30, "duration_min": 60}, "traffic_operator"),
            ("incidents_list", "GET", "/api/v1/incidents", None, None),
            ("incident_create", "POST", "/api/v1/incidents", {"road_id": road, "type": "major_accident", "capacity_multiplier": 0.3, "duration_min": 30}, "traffic_operator"),
            ("emergency_facilities", "GET", f"/api/v1/emergency/facilities?lat={p['Z01']['lat']}&lon={p['Z01']['lon']}", None, None),
            ("emergency_request", "POST", "/api/v1/emergency/requests", {"origin": p["Z01"], "strategies": ["E1", "E2", "E3"]}, "emergency_operator"),
            ("scenarios", "GET", "/api/v1/scenarios", None, None),
            ("simulation_status", "GET", "/api/v1/simulation/status", None, None),
            ("demand_hour", "GET", "/api/v1/demand?window=hour", None, None),
            ("demand_profile", "GET", "/api/v1/demand/profile", None, None),
            ("demand_od_matrix", "GET", "/api/v1/demand/od-matrix?window=hour", None, None),
            ("analytics_congestion", "GET", "/api/v1/analytics/congestion", None, None),
            ("analytics_bottlenecks", "GET", "/api/v1/analytics/bottlenecks", None, None),
            ("analytics_network_health", "GET", "/api/v1/analytics/network-health", None, None),
            ("analytics_replay", "GET", "/api/v1/analytics?run_id=replay&window=hour", None, None),
            ("evaluation_results", "GET", "/api/v1/evaluation/results", None, None),
            ("evaluation_artifacts", "GET", "/api/v1/evaluation/artifacts", None, None),
        ]
        index = []
        for name, method, path, body, role in calls:
            headers = h.get(role) if role else None
            r = c.request(method, path, json=body, headers=headers)
            try:
                data = r.json()
            except ValueError:
                data = {"raw": r.text[:500]}
            ex = {"request": {"method": method, "path": path, "body": body, "role": role},
                  "status": r.status_code, "response": trim(data)}
            (OUT / "examples" / f"{name}.json").write_text(json.dumps(ex, indent=1, default=str), encoding="utf-8")
            index.append({"name": name, "method": method, "path": path, "role": role, "status": r.status_code})
            print(f"{r.status_code} {method} {path}", file=sys.stderr)
        (OUT / "examples" / "_index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    print(json.dumps(index, indent=1))


if __name__ == "__main__":
    main()
