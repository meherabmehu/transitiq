"""Digital-twin simulation service: catalog, determinism, conservation, lifecycle, hooks.

Builds the real V2.1 network setup once per module (~25 s: k-shortest candidate paths).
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
from tests.helpers import TOKENS, auth


REPO = Path(__file__).resolve().parents[2]
SCENARIOS = REPO / "datasets" / "scenarios"


@pytest.fixture(scope="module")
def cfg() -> dict:
    return sim.load_engine_config("v2.1")


@pytest.fixture(scope="module")
def setup(cfg: dict):
    return sim.get_setup(cfg)


@pytest.fixture
def ctx() -> SimpleNamespace:
    return SimpleNamespace(scenarios_dir=SCENARIOS, version="v2.1")


def make_service(ctx, cfg, setup, tmp_path: Path, **kw) -> sim.SimulationServiceImpl:
    settings = sim.SimulationSettings(sim_runs_dir=tmp_path / "runs", sim_prewarm=False,
                                      sim_step_wait_s=30)
    return sim.SimulationServiceImpl(ctx, kw.pop("bus", None), kw.pop("incidents", None),
                                     settings, cfg=cfg, setup_provider=lambda _c: setup, **kw)


def wait_state(service, *states, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = service.current()
        if status.state in states:
            return status
        time.sleep(0.02)
    raise AssertionError(f"state {service.current().state} not in {states}")


def plan(cfg, setup, scenario_id: str) -> sim.ScenarioPlan:
    index = {str(r): i for i, r in enumerate(setup.net.road_id)}
    return sim.ScenarioCatalog(SCENARIOS).plan(scenario_id, cfg, index)


def test_catalog_lists_all_twenty_scenarios() -> None:
    summaries = sim.ScenarioCatalog(SCENARIOS).summaries()
    assert [s.scenario_id for s in summaries] == [f"S{i:02d}" for i in range(1, 21)]
    by_id = {s.scenario_id: s for s in summaries}
    assert by_id["S07"].title == "Complete road closure"
    assert by_id["S07"].incident_configuration["capacity_multiplier"] == 0.0
    assert by_id["S07"].twin_support == "full"
    assert by_id["S12"].twin_support == "demand_only"


def test_scenario_plans(cfg, setup) -> None:
    s07 = plan(cfg, setup, "S07")
    assert len(s07.incidents) == 1 and s07.incidents[0]["closed"] is True
    assert s07.incidents[0]["start"] == (9 * 60 + 4) // 5
    s08 = plan(cfg, setup, "S08")
    assert s08.network and s08.network[0]["capacity_multiplier"] == 0.86 and not s08.incidents
    assert len(plan(cfg, setup, "S19").incidents) == 2
    s04 = plan(cfg, setup, "S04")
    assert s04.weekend is True and s04.volume_scale == 0.75
    s01 = plan(cfg, setup, "S01")
    assert s01.end_interval == (8 * 60 + 120 + 180) // 5


def run_twin(cfg, setup, seed: int, n: int, scenario: str = "S01", live=None):
    twin = sim.DigitalTwin(cfg, setup, plan(cfg, setup, scenario), seed, live_effects=live)
    frames = [twin.step() for _ in range(n)]
    return twin, frames


def test_same_seed_same_state_and_conservation(cfg, setup) -> None:
    a, fa = run_twin(cfg, setup, 7, 20)
    b, fb = run_twin(cfg, setup, 7, 20)
    c, fc = run_twin(cfg, setup, 8, 20)
    for key in ("speed_kph", "flow_vph", "queue_veh", "congestion"):
        np.testing.assert_array_equal(fa[-1][key], fb[-1][key])
    assert fa[-1]["kpis"]["counters"] == fb[-1]["kpis"]["counters"]
    assert fa[-1]["kpis"]["counters"] != fc[-1]["kpis"]["counters"]
    assert a.max_abs_residual < 1e-6 and c.max_abs_residual < 1e-6
    assert a.sim_time().isoformat() == "2026-09-01T01:40:00+06:00"
    assert a.step_time_summary()["n"] == 20.0


def test_live_closure_changes_the_twin(cfg, setup) -> None:
    edge = 100
    road = str(setup.net.road_id[edge])
    live = lambda: {road: {"closed": True, "capacity_multiplier": 0.0,  # noqa: E731
                           "speed_multiplier": 1.0, "incident_ids": ["inc_x"]}}
    # 07:00 start: run the morning build-up, compare closed vs open at the same seed
    base, fb = run_twin(cfg, setup, 3, 100)
    closed, fc = run_twin(cfg, setup, 3, 100, live=live)
    assert fc[-1]["closed"][edge] and not fb[-1]["closed"][edge]
    assert fc[-1]["flow_vph"][edge] == 0.0
    assert fc[-1]["kpis"]["live_incidents"] == 1
    assert fb[-1]["kpis"]["counters"] != fc[-1]["kpis"]["counters"]
    assert closed.max_abs_residual < 1e-6


def test_service_lifecycle_step_reset_determinism(ctx, cfg, setup, tmp_path) -> None:
    service = make_service(ctx, cfg, setup, tmp_path)
    with pytest.raises(AppError) as excinfo:
        service.step(SimulationStepRequest(intervals=1), "admin")
    assert excinfo.value.status_code == 409
    assert service.current().state is SimulationState.IDLE
    status = service.initialize(SimulationStartRequest(scenario_id="S05", seed=11), "admin")
    assert status.state in (SimulationState.INITIALIZING, SimulationState.PAUSED)
    status = wait_state(service, SimulationState.PAUSED)
    assert status.interval == 0 and status.sim_time.isoformat() == "2026-09-01T00:00:00+06:00"
    first = service.step(SimulationStepRequest(intervals=12), "admin")
    assert first.state is SimulationState.PAUSED and first.interval == 12
    assert first.kpis["max_abs_conservation_residual"] < 1e-6
    assert first.step_time_ms["n"] == 12.0 and first.simulated is True
    state = service.state()
    assert len(state["road_ids"]) == 517 and len(state["speed_kph"]) == 517
    assert state["interval"] == 11 and state["simulated"] is True
    reset = service.reset("admin")
    wait_state(service, SimulationState.PAUSED)
    assert service.current().interval == 0 and reset.run_id != first.run_id
    again = service.step(SimulationStepRequest(intervals=12), "admin")
    assert again.kpis["counters"] == first.kpis["counters"]
    stopped = service.stop("admin")
    assert stopped.state is SimulationState.IDLE
    saved = json.loads(Path(stopped.result_path).read_text(encoding="utf-8"))
    assert saved["intervals"] == 12 and len(saved["timeseries"]) == 12
    assert saved["simulated"] is True and saved["max_abs_conservation_residual"] < 1e-6
    assert service.current().state is SimulationState.IDLE
    assert {r["run_id"] for r in service.list_runs()} >= {first.run_id, again.run_id}
    assert service.run_result(again.run_id)["seed"] == 11
    service.close()


def test_start_pause_resume_and_completion(ctx, cfg, setup, tmp_path) -> None:
    service = make_service(ctx, cfg, setup, tmp_path)
    service.start(SimulationStartRequest(scenario_id="S01", seed=1, speed=600), "admin")
    wait_state(service, SimulationState.RUNNING)
    with pytest.raises(AppError) as excinfo:  # 409 while running
        service.step(SimulationStepRequest(intervals=1), "admin")
    assert excinfo.value.status_code == 409
    time.sleep(1.3)  # 600 simulated s per wall s -> one interval per 0.5 s
    paused = service.pause("admin")
    time.sleep(0.2)
    at_pause = service.current().interval
    assert paused.state is SimulationState.PAUSED and 1 <= at_pause <= 5
    time.sleep(0.7)
    assert service.current().interval == at_pause  # really paused
    service.resume("admin")
    time.sleep(0.8)
    assert service.current().interval > at_pause
    service.pause("admin")
    run = service._run
    run.twin.total_intervals = run.twin.interval + 2  # shorten the horizon for the test
    done = service.step(SimulationStepRequest(intervals=5), "admin")
    assert done.state is SimulationState.COMPLETED and done.progress == 1.0
    assert Path(done.result_path).is_file()
    with pytest.raises(AppError):
        service.resume("admin")
    service.close()


def test_failure_is_reported(ctx, cfg, tmp_path) -> None:
    def broken(_cfg):
        raise RuntimeError("network unavailable")

    service = make_service(ctx, cfg, None, tmp_path)
    service._setup_provider = broken
    service.initialize(SimulationStartRequest(scenario_id="S01"), "admin")
    status = wait_state(service, SimulationState.FAILED)
    assert "network unavailable" in status.error
    assert service.status().value == "degraded"
    service.close()


def test_strategy_hook_and_validation(ctx, cfg, setup, tmp_path) -> None:
    calls = {"split": 0}

    def factory(base):
        class Counting(base):
            def split_demand(self, *args, **kwargs):
                calls["split"] += 1
                return super().split_demand(*args, **kwargs)

        return Counting

    service = make_service(ctx, cfg, setup, tmp_path, strategies={"counting": factory})
    with pytest.raises(AppError) as excinfo:
        service.initialize(SimulationStartRequest(scenario_id="S01", strategy="nope"), "a")
    assert excinfo.value.code == "UNKNOWN_STRATEGY"
    with pytest.raises(AppError) as excinfo:
        service.initialize(SimulationStartRequest(scenario_id="S99"), "a")
    assert excinfo.value.status_code == 404
    service.initialize(SimulationStartRequest(scenario_id="S01", strategy="counting",
                                              adoption=0.25), "a")
    wait_state(service, SimulationState.PAUSED)
    service.step(SimulationStepRequest(intervals=3), "a")
    assert calls["split"] == 3 and service._run.twin.model.adoption == 0.25
    service.close()


def test_routes_and_websocket_frames(client: TestClient, ctx, cfg, setup, tmp_path) -> None:
    container = client.app.state.container
    service = make_service(ctx, cfg, setup, tmp_path, bus=container.event_bus)
    container.services.register(service)
    scenarios = client.get("/api/v1/scenarios")
    assert scenarios.status_code == 200 and len(scenarios.json()) == 20
    with client.websocket_connect("/api/v1/ws") as ws:
        assert ws.receive_json()["type"] == "connection.ack"
        ws.send_json({"type": "auth", "token": TOKENS["traffic_operator"]})
        assert ws.receive_json()["type"] == "auth.ack"
        ws.send_json({"type": "subscribe", "channels": ["simulation"]})
        assert ws.receive_json()["type"] == "subscription.ack"
        body = {"scenario_id": "S07", "seed": 5, "speed": 600}
        assert client.post("/api/v1/simulation/start", json=body,
                           headers=auth("traffic_operator")).status_code == 403
        started = client.post("/api/v1/simulation/start", json=body, headers=auth("admin"))
        assert started.status_code == 200, started.text
        types = []
        frame = None
        while frame is None:
            event = ws.receive_json()
            types.append(event["type"])
            if event["type"] == "simulation.frame":
                frame = event
        paused = client.post("/api/v1/simulation/pause", headers=auth("admin"))
        assert paused.status_code == 200 and paused.json()["state"] == "paused"
    assert "simulation.initialized" in types
    assert frame["channel"] == "simulation" and frame["payload"]["simulated"] is True
    assert len(frame["payload"]["speed_kph"]) == 517 and frame["payload"]["interval"] == 0
    assert len(json.dumps(frame)) < 20_000
    status = client.get("/api/v1/simulation/status").json()
    assert status["scenario_id"] == "S07" and status["simulated"] is True
    service.close()
