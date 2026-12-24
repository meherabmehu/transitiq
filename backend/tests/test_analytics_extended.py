"""Demand and analytics endpoints added for C4 / F10 / F15 / F20: corridors, directional demand,
utilization, incident impact, evaluation comparison matrix and CSV export. All labelled synthetic."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import token_configs

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not (REPO / "datasets/synthetic/v2_1/historical_traffic.parquet").is_file(),
                                reason="local-only traffic tables are not present")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("an")
    s = Settings(_env_file=None, environment="test", database_url=f"sqlite:///{(tmp / 'a.db').as_posix()}",
                 db_auto_migrate=True, log_level="ERROR", project_root=REPO, auth_tokens=token_configs(),
                 replay_speed=0.0, ws_broadcast_enabled=False)
    with TestClient(create_app(s)) as c:
        yield c


def test_corridors_are_inter_zonal_sorted_and_synthetic(client):
    r = client.get("/api/v1/demand/corridors?top=10").json()
    c = r["corridors"]
    assert r["synthetic"] is True and len(c) == 10
    assert all(x["origin_zone"] != x["destination_zone"] for x in c)
    trips = [x["mean_trips_per_day"] for x in c]
    assert trips == sorted(trips, reverse=True)
    assert all(x["direction"] in {"N", "NE", "E", "SE", "S", "SW", "W", "NW"} for x in c)


def test_directional_shares_are_consistent(client):
    z = client.get("/api/v1/demand/directional").json()["zones"]
    assert {x["period"] for x in z} == {"am_peak_07_10", "pm_peak_16_19", "all_day"}
    for x in z:
        if x["outbound_share"] is not None:
            assert 0.0 <= x["outbound_share"] <= 1.0
            assert x["net_outbound_per_day"] == pytest.approx(x["produced_per_day"] - x["attracted_per_day"], abs=1e-3)


def test_utilization_uses_observed_columns_only(client):
    r = client.get("/api/v1/analytics/utilization?interval=7872&limit=5").json()
    assert r["interval"] == 7872 and r["time_basis"] == "replay" and r["synthetic"] is True
    assert len(r["utilization"]) == 517 and len(r["hotspots"]) == 5
    assert sum(b["roads"] for b in r["histogram"]) == sum(v is not None for v in r["utilization"])
    assert client.get("/api/v1/analytics/utilization?interval=999999").status_code == 422


def test_incident_impact_covers_dataset_incidents(client):
    r = client.get("/api/v1/analytics/incident-impact").json()
    assert r["synthetic"] is True and len(r["incidents"]) > 0
    # on-road speed is meaningless on a closed (emptied) road: it must not be reported
    assert all(x["mean_speed_change_kph"] is None for x in r["incidents"] if x["road_closed"])
    ups = [x["upstream_mean_speed_change_kph"] for x in r["incidents"]
           if x["road_closed"] and x["upstream_mean_speed_change_kph"] is not None]
    assert ups, "closures must report the upstream (spillback) impact"


def test_evaluation_compare_matrix(client):
    r = client.get("/api/v1/evaluation/compare?metric=tstt_veh_h")
    if r.status_code == 503:
        pytest.skip("no evaluation summary stored")
    body = r.json()
    assert body["result_type"] == "simulation" and body["cells"]
    assert {c["scenario_id"] for c in body["cells"]} <= set(body["scenarios"])
    assert client.get("/api/v1/evaluation/compare?metric=nope").status_code == 404


@pytest.mark.parametrize("name", ["demand_profile", "demand_corridors", "demand_directional", "bottlenecks",
                                  "utilization"])
def test_csv_exports(client, name):
    r = client.get(f"/api/v1/analytics/export/{name}.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "synthetic" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) > 0


def test_unknown_export_is_rejected(client):
    assert client.get("/api/v1/analytics/export/secrets.csv").status_code == 422


def test_artifacts_cover_hardening_and_engineering_results(client):
    listing = client.get("/api/v1/evaluation/artifacts").json()
    assert "experiments/phase2b/hardening/results" in listing
    assert "backend/docs/results" in listing
    summary = client.get("/api/v1/evaluation/artifacts/hardening/diversion_study_summary.csv")
    assert summary.status_code == 200
    body = summary.json()
    assert body["n_rows"] == len(body["rows"]) > 0 and body["columns"]
    assert client.get("/api/v1/evaluation/artifacts/engineering/load_test.json").status_code == 200


def test_artifact_paths_are_confined(client):
    assert client.get("/api/v1/evaluation/artifacts/secrets/x.json").status_code == 422
    assert client.get("/api/v1/evaluation/artifacts/ml/..%2F..%2Fconfig.json").status_code in (404, 422)
    assert client.get("/api/v1/evaluation/artifacts/ml/run.log").status_code == 422
    assert client.get("/api/v1/evaluation/artifacts/ml/absent.json").status_code == 404
