"""Diversion-impact jobs (F06): queueing, validation, failure reporting and the matched-pair results.

The simulation itself is exercised by experiments/phase2b (about a minute per call); here a stub
runner stands in so the job lifecycle is tested quickly and deterministically.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.domains.routing import DiversionImpactRequest
from app.services.impact import MAX_PENDING, NetworkImpactServiceImpl

REPO = Path(__file__).resolve().parents[2]
ROAD = "5612405821_6897347988_0"


def _ctx():
    return SimpleNamespace(repo_root=REPO, road_ids=[ROAD, "1_2_0"])


def _wait(svc, job_id, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = svc.get(job_id)
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_job_lifecycle_passes_arguments_and_labels_synthetic():
    seen = {}

    def runner(**kw):
        seen.update(kw)
        return {"delta_TSTT_veh_h": 1.5}

    svc = NetworkImpactServiceImpl(_ctx(), runner=runner)
    job = svc.submit(DiversionImpactRequest(source_road_id=ROAD, diversion_pct=30, duration_min=60, seed=7),
                     requested_by="op")
    assert job["status"] in ("queued", "running", "completed") and job["synthetic"] is True
    assert job["poll"] == f"/api/v1/impact/diversions/{job['job_id']}"
    done = _wait(svc, job["job_id"])
    assert done["status"] == "completed" and done["result"] == {"delta_TSTT_veh_h": 1.5}
    assert seen == {"source_road_id": ROAD, "diversion_pct": 30.0, "start_interval": 96,
                    "duration_intervals": 12, "seed": 7}
    assert [j["job_id"] for j in svc.list_jobs()] == [job["job_id"]]


def test_runner_errors_are_reported_on_the_job_not_raised():
    def bad(**kw):
        raise ValueError("invalid arguments")

    svc = NetworkImpactServiceImpl(_ctx(), runner=bad)
    done = _wait(svc, svc.submit(DiversionImpactRequest(source_road_id=ROAD, diversion_pct=10))["job_id"])
    assert done["status"] == "failed" and done["error"]["code"] == "INVALID_DIVERSION"
    assert done["result"] is None


def test_unknown_road_and_unknown_job_are_404():
    svc = NetworkImpactServiceImpl(_ctx(), runner=lambda **kw: {})
    with pytest.raises(AppError) as e:
        svc.submit(DiversionImpactRequest(source_road_id="9_9_0", diversion_pct=10))
    assert e.value.status_code == 404 and e.value.code == "UNKNOWN_ROAD"
    with pytest.raises(AppError) as e:
        svc.get("imp_000000000000")
    assert e.value.code == "IMPACT_JOB_NOT_FOUND"


def test_queue_is_bounded():
    gate = threading.Event()

    def slow(**kw):
        gate.wait(5)
        return {}

    svc = NetworkImpactServiceImpl(_ctx(), runner=slow)
    try:
        for _ in range(MAX_PENDING):
            svc.submit(DiversionImpactRequest(source_road_id=ROAD, diversion_pct=10))
        with pytest.raises(AppError) as e:
            svc.submit(DiversionImpactRequest(source_road_id=ROAD, diversion_pct=10))
        assert e.value.status_code == 429
    finally:
        gate.set()


def test_matched_pairs_come_from_the_experiment_results():
    path = REPO / "experiments" / "phase2b" / "results" / "network_impact_pairs_results.csv"
    svc = NetworkImpactServiceImpl(_ctx(), runner=lambda **kw: {})
    if not path.is_file():
        with pytest.raises(AppError) as e:
            svc.pairs()
        assert e.value.status_code == 503
        return
    out = svc.pairs()
    assert out["n_rows"] >= 1 and out["synthetic"] is True and out["result_type"] == "simulation"
    assert out["source"].endswith("network_impact_pairs_results.csv")
    assert 0.0 <= out["share_improving"] <= 1.0
