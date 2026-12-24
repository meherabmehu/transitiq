"""Paired digital-twin comparisons: pairing invariants, determinism, deltas, observation layer,
bounded queue / retention, live-twin strategy hook and route permissions.

Uses the real V2.1 network setup (built once per test process, shared with
test_simulation_service.py) and short windows (01:00-01:15) to stay fast.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.errors import AppError
from app.domains.simulation import SimulationStartRequest, SimulationState, SimulationStepRequest
from app.services import simulation as sim
from app.services import twin_compare as tc
from tests.helpers import auth

REPO = Path(__file__).resolve().parents[2]
SCENARIOS = REPO / "datasets" / "scenarios"
TRAFFIC = REPO / "datasets" / "synthetic" / "v2_1" / "historical_traffic.parquet"
SHORT = {"eval_start": "01:00", "eval_minutes": 10, "drain_minutes": 5,
         "strategy_warmup_minutes": 5}


@pytest.fixture(scope="module")
def cfg() -> dict:
    return sim.load_engine_config("v2.1")


@pytest.fixture(scope="module")
def setup(cfg: dict):
    return sim.get_setup(cfg)


@pytest.fixture(scope="module")
def cache_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("twin_cache")


@pytest.fixture
def ctx() -> SimpleNamespace:
    return SimpleNamespace(scenarios_dir=SCENARIOS, version="v2.1")


def service(ctx, cfg, setup, tmp_path, cache_dir, **kw) -> tc.TwinComparisonService:
    return tc.TwinComparisonService(ctx, None, kw.pop("bus", None), runs_dir=tmp_path, cfg=cfg,
                                    setup_provider=lambda _c: setup, cache_dir=cache_dir, **kw)


def wait(svc: tc.TwinComparisonService, cid: str, timeout: float = 300.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = svc.get(cid)
        if data["state"] not in ("queued", "running"):
            return data
        time.sleep(0.1)
    raise AssertionError(f"comparison {cid} still {svc.get(cid)['state']}")


def run(svc, **kw) -> dict:
    body = {"scenario_id": "S07", "seed": 3, **SHORT, **kw}
    data = wait(svc, svc.create(tc.ComparisonRequest(**body), "admin")["comparison_id"])
    assert data["state"] == "completed", data.get("error")
    return data


def test_pairing_determinism_and_deltas(ctx, cfg, setup, tmp_path, cache_dir) -> None:
    svc = service(ctx, cfg, setup, tmp_path, cache_dir)
    first = run(svc, baseline_strategy="B", treatment_strategy="D", adoption=0.5)
    other = run(svc, baseline_strategy="B", treatment_strategy="A", adoption=0.5)
    again = wait(svc, svc.rerun(first["comparison_id"], "admin")["comparison_id"])
    kb, ko, ka = (d["result"]["kpis"] for d in (first, other, again))
    # identical inputs -> identical baseline side, whatever the treatment
    assert kb["baseline"] == ko["baseline"]
    # same seed reproduces both sides (deterministic reset)
    assert ka == kb and again["rerun_of"] == first["comparison_id"]
    # deltas are treatment - baseline
    for key, value in kb["delta"].items():
        assert value == pytest.approx(kb["treatment"][key] - kb["baseline"][key], abs=1e-12)
    for side in ("baseline", "treatment"):
        assert kb[side]["max_conservation_residual"] < 1e-6
        assert kb[side]["generated_trips"] > 0
    assert kb["treatment"]["adopted_trips"] > 0 and kb["baseline"]["adopted_trips"] > 0
    assert first["execution"] == "lockstep_paired" and first["simulated"] is True
    w = first["window"]
    assert (w["strategies_active_from"], w["evaluation_start"], w["demand_end"], w["end"]) == \
        (11, 12, 14, 15)
    series = first["result"]["timeseries"]
    assert [r["interval"] for r in series] == [11, 12, 13, 14]
    assert series[0]["delta_veh_h"] == pytest.approx(
        series[0]["treatment"]["veh_h"] - series[0]["baseline"]["veh_h"])
    svc.close()


def test_zero_adoption_reproduces_canonical_exactly(ctx, cfg, setup, tmp_path, cache_dir) -> None:
    svc = service(ctx, cfg, setup, tmp_path, cache_dir)
    data = run(svc, baseline_strategy="canonical", treatment_strategy="D", adoption=0.0)
    k = data["result"]["kpis"]
    assert all(v == 0.0 for v in k["delta"].values()), k["delta"]
    assert k["treatment"]["adopted_trips"] == 0.0
    svc.close()


def test_canonical_side_matches_the_live_twin(ctx, cfg, setup, tmp_path, cache_dir) -> None:
    svc = service(ctx, cfg, setup, tmp_path, cache_dir)
    data = run(svc, baseline_strategy="canonical", treatment_strategy="B", adoption=0.5)
    catalog = sim.ScenarioCatalog(SCENARIOS)
    index = {str(r): i for i, r in enumerate(setup.net.road_id)}
    twin = sim.DigitalTwin(cfg, setup, catalog.plan("S07", cfg, index), 3)
    frames = [twin.step() for _ in range(15)]
    for row in data["result"]["timeseries"][:3]:  # demand identical until the demand end (14)
        t = row["interval"]
        assert row["baseline"]["in_network"] == pytest.approx(
            frames[t]["kpis"]["counters"]["in_network"], rel=1e-12, abs=1e-9)
    playback = svc.frames(data["comparison_id"], 12, 2)
    assert [f["interval"] for f in playback["frames"]] == [12, 13]
    f = playback["frames"][0]
    assert len(f["baseline"]["speed_kph"]) == len(playback["road_ids"]) == 517
    np.testing.assert_allclose(np.array(f["delta"]["queue_veh"]),
                               np.round(np.array(f["treatment"]["queue_veh"])
                                        - np.array(f["baseline"]["queue_veh"]), 2), atol=0.011)
    svc.close()


def test_observation_layer_resolution(ctx, cfg, setup, tmp_path, cache_dir) -> None:
    svc = service(ctx, cfg, setup, tmp_path, cache_dir)
    s12 = svc._observation(tc.ComparisonRequest(scenario_id="S12"))
    s13 = svc._observation(tc.ComparisonRequest(scenario_id="S13"))
    off = svc._observation(tc.ComparisonRequest(scenario_id="S12",
                                                apply_scenario_observation=False))
    assert s12.sensor_missing_rate == 0.2 and s13.delay_intervals == 1
    assert off.sensor_missing_rate == 0.0
    a = tc.failed_sensor_mask(517, 0.2, 7)
    assert (a == tc.failed_sensor_mask(517, 0.2, 7)).all() and 60 < a.sum() < 150
    # delayed observations change the coordinated side only through what it observes
    base = run(svc, baseline_strategy="canonical", treatment_strategy="D", adoption=1.0)
    late = run(svc, baseline_strategy="canonical", treatment_strategy="D", adoption=1.0,
               observation={"delay_intervals": 2})
    assert base["result"]["kpis"]["baseline"] == late["result"]["kpis"]["baseline"]
    assert late["observation"]["delay_intervals"] == 2
    svc.close()


@pytest.mark.skipif(not TRAFFIC.is_file(), reason="local historical traffic table not present")
def test_predictive_strategy_and_prediction_error(ctx, cfg, setup, tmp_path, cache_dir) -> None:
    svc = service(ctx, cfg, setup, tmp_path, cache_dir, traffic_path=TRAFFIC)
    clean = run(svc, baseline_strategy="B", treatment_strategy="F", adoption=1.0)
    noisy = run(svc, baseline_strategy="B", treatment_strategy="F", adoption=1.0,
                observation={"prediction_sigma": 0.5})
    assert clean["result"]["kpis"]["baseline"] == noisy["result"]["kpis"]["baseline"]
    assert clean["result"]["kpis"]["treatment"]["max_conservation_residual"] < 1e-6
    assert (cache_dir / "hist_profile_v2_1_weekday_train.npy").is_file()
    svc.close()


def test_bounded_queue_retention_and_cancel(ctx, cfg, setup, tmp_path, cache_dir) -> None:
    svc = service(ctx, cfg, setup, tmp_path, cache_dir, max_queue=1, keep_results=2,
                  keep_frames_in_memory=1)
    req = tc.ComparisonRequest(scenario_id="S07", seed=3, baseline_strategy="B",
                               treatment_strategy="D", **SHORT)
    first = svc.create(req, "admin")
    with pytest.raises(AppError) as excinfo:
        svc.create(req, "admin")
    assert excinfo.value.status_code == 429
    wait(svc, first["comparison_id"])
    ids = [first["comparison_id"]]
    for _ in range(2):
        ids.append(wait(svc, svc.create(req, "admin")["comparison_id"])["comparison_id"])
    files = sorted(p.stem for p in (tmp_path / "comparisons").glob("cmp_*.json"))
    assert files == sorted(ids[1:])  # newest two kept on disk
    assert not (tmp_path / "comparisons" / f"{ids[0]}.npz").exists()
    assert len(svc._frames) == 1 and len(svc._jobs) <= 2
    # frames of an evicted in-memory job come back from disk
    assert svc.frames(ids[1], None, 1)["frames"][0]["interval"] == 11
    queued = svc.create(req.model_copy(update={"seed": 9}), "admin")
    cancelled = svc.cancel(queued["comparison_id"], "admin")
    assert cancelled["state"] in ("cancelled", "running")
    assert wait(svc, queued["comparison_id"])["state"] == "cancelled"
    with pytest.raises(AppError):
        svc.create(tc.ComparisonRequest(scenario_id="S99"), "admin")
    svc.close()


def test_live_twin_strategy_hook(ctx, cfg, setup, tmp_path) -> None:
    settings = sim.SimulationSettings(sim_runs_dir=tmp_path / "runs", sim_prewarm=False,
                                      sim_step_wait_s=60)
    svc = sim.SimulationServiceImpl(ctx, None, None, settings, strategies=tc.policy_factories(),
                                    cfg=cfg, setup_provider=lambda _c: setup)
    svc.initialize(SimulationStartRequest(scenario_id="S07", seed=3, strategy="D",
                                          adoption=0.5), "admin")
    deadline = time.monotonic() + 60
    while svc.current().state is not SimulationState.PAUSED and time.monotonic() < deadline:
        time.sleep(0.05)
    status = svc.step(SimulationStepRequest(intervals=4), "admin")
    assert status.interval == 4 and status.kpis["max_abs_conservation_residual"] < 1e-6
    model = svc._run.twin.model
    assert type(model).__name__ == "LivePolicyD" and model.stats["adopted_veh"] > 0
    svc.close()


def test_routes_and_permissions(client: TestClient, ctx, cfg, setup, tmp_path, cache_dir) -> None:
    container = client.app.state.container
    svc = service(ctx, cfg, setup, tmp_path, cache_dir, bus=container.event_bus)
    container.services.register(svc)  # the app mounts /twin itself
    caps = client.get("/api/v1/twin/scenarios/capabilities")
    assert caps.status_code == 200 and len(caps.json()["scenarios"]) == 20
    body = {"scenario_id": "S07", "seed": 3, "baseline_strategy": "B",
            "treatment_strategy": "D", **SHORT}
    assert client.post("/api/v1/twin/comparisons", json=body).status_code == 401
    assert client.post("/api/v1/twin/comparisons", json=body,
                       headers=auth("traffic_operator")).status_code == 403
    assert client.post("/api/v1/twin/comparisons", json={**body, "adoption": 2},
                       headers=auth("admin")).status_code == 422
    created = client.post("/api/v1/twin/comparisons", json=body, headers=auth("admin"))
    assert created.status_code == 202, created.text
    cid = created.json()["comparison_id"]
    assert client.get(f"/api/v1/twin/comparisons/{cid}").status_code == 401
    wait(svc, cid)
    got = client.get(f"/api/v1/twin/comparisons/{cid}", headers=auth("emergency_operator"))
    assert got.status_code == 200 and got.json()["state"] == "completed"
    assert "timeseries" not in got.json()["result"]
    assert set(got.json()["kpis"]) >= {"baseline", "treatment", "delta"}
    series = client.get(f"/api/v1/twin/comparisons/{cid}/timeseries",
                        headers=auth("traffic_operator"))
    assert series.status_code == 200 and len(series.json()["timeseries"]) == 4
    frames = client.get(f"/api/v1/twin/comparisons/{cid}/frames?from_interval=12&limit=2",
                        headers=auth("traffic_operator")).json()
    assert [f["interval"] for f in frames["frames"]] == [12, 13]
    assert client.post(f"/api/v1/twin/comparisons/{cid}/rerun",
                       headers=auth("traffic_operator")).status_code == 403
    rerun = client.post(f"/api/v1/twin/comparisons/{cid}/rerun", headers=auth("admin"))
    assert rerun.status_code == 202
    wait(svc, rerun.json()["comparison_id"])
    listing = client.get("/api/v1/twin/comparisons", headers=auth("traffic_operator")).json()
    assert {x["comparison_id"] for x in listing} >= {cid, rerun.json()["comparison_id"]}
    saved = json.loads((tmp_path / "comparisons" / f"{cid}.json").read_text(encoding="utf-8"))
    assert saved["simulated"] is True and saved["result"]["kpis"]["delta_definition"] == \
        "treatment - baseline"
    assert client.get("/api/v1/twin/comparisons/cmp_unknown_1",
                      headers=auth("admin")).status_code == 404
    svc.close()


def test_emergency_probe_route_permissions(client: TestClient, ctx, cfg, setup, tmp_path,
                                          cache_dir) -> None:
    container = client.app.state.container
    svc = service(ctx, cfg, setup, tmp_path, cache_dir, bus=container.event_bus)
    container.services.register(svc)
    body = {"origin_node": 1, "destination_node": 2}
    assert client.post("/api/v1/twin/emergency-probes", json=body).status_code == 401
    assert client.post("/api/v1/twin/emergency-probes", json=body,
                       headers=auth("traffic_operator")).status_code == 403
    missing_time = client.post("/api/v1/twin/emergency-probes", json=body,
                               headers=auth("emergency_operator"))
    assert missing_time.status_code == 422
    assert client.post("/api/v1/twin/emergency-probes", json={**body, "vehicle_type": "taxi"},
                       headers=auth("emergency_operator")).status_code == 422
    svc.close()
