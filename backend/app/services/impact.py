"""Network impact of a diversion (F06; C3, C6): asynchronous what-if jobs and the matched-pair results.

One what-if runs two paired simulations (reference: capacity incident on the source road, no
diversion; intervention: the same incident and ``diversion_pct`` % of the affected trips moved to
one legal alternative per OD) from a shared warm-up, using ``experiments/phase2b/impact.py`` on
the synthetic V2.1 network in the fluid queue model. A cold call takes about a minute, so the API
queues the job (202) and the client polls ``GET /impact/diversions/{job_id}``. Results are
simulation outputs on synthetic data, never measurements.
"""

from __future__ import annotations

import importlib
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.core.errors import AppError
from app.domains.base import ServiceStatus
from app.domains.routing import IMPACT_INFO, DiversionImpactRequest

LIMITATION = ("Simulation result on the synthetic V2.1 network (fluid queue model); signal timings are assumed, "
              "demand above 0.6 of capacity degrades and 0.7 or more gridlocks; not a Dhaka measurement.")
MAX_PENDING = 4
MAX_JOBS = 200


class ImpactJobNotFoundError(AppError):
    def __init__(self, job_id: str) -> None:
        super().__init__(404, "IMPACT_JOB_NOT_FOUND", f"No diversion-impact job {job_id!r}.", {"job_id": job_id})


class ImpactQueueFullError(AppError):
    def __init__(self) -> None:
        super().__init__(429, "IMPACT_QUEUE_FULL", f"{MAX_PENDING} diversion-impact jobs are already queued; retry later.",
                         headers={"Retry-After": "60"})


class UnknownRoadError(AppError):
    def __init__(self, road_id: str) -> None:
        super().__init__(404, "UNKNOWN_ROAD", f"Road {road_id!r} is not in the simulation network.", {"road_id": road_id})


class NetworkImpactServiceImpl:
    info = IMPACT_INFO

    def __init__(self, ctx: Any, runner: Any = None) -> None:
        self.ctx = ctx
        self._runner = runner  # callable(**kwargs) -> dict; injected in tests
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="impact")
        self._pairs_cache: dict[str, Any] | None = None

    # -- helpers ---------------------------------------------------------------------------
    implementation = "asynchronous paired simulation jobs (experiments/phase2b/impact.py)"

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    def queue_status(self) -> dict[str, Any]:
        with self._lock:
            pending = sum(j["status"] in ("queued", "running") for j in self._jobs.values())
        return {"pending_jobs": pending, "max_pending": MAX_PENDING, "jobs_kept": len(self._jobs), "max_jobs": MAX_JOBS}

    def _load_runner(self):
        if self._runner is None:
            from app.services.simulation import ensure_engine_importable

            ensure_engine_importable(Path(self.ctx.repo_root))
            exp = Path(self.ctx.repo_root) / "experiments" / "phase2b"
            if str(exp) not in sys.path:
                sys.path.insert(0, str(exp))
            self._runner = importlib.import_module("impact").assess_diversion
        return self._runner

    @staticmethod
    def _interval_of_day(start: Any) -> int:
        if start is None:
            return 96  # 08:00, the morning peak of the evaluation protocol
        return (start.hour * 60 + start.minute) // 5

    # -- API -------------------------------------------------------------------------------
    def submit(self, request: DiversionImpactRequest, requested_by: str | None = None) -> dict[str, Any]:
        if request.source_road_id not in set(self.ctx.road_ids):
            raise UnknownRoadError(request.source_road_id)
        start = self._interval_of_day(request.start)
        if not 1 <= start < 250:
            raise AppError(422, "INVALID_START", "start must be between 00:05 and 20:45 so the run and its "
                           "recovery fit in one day.", {"start_interval": start})
        kwargs = {"source_road_id": request.source_road_id, "diversion_pct": float(request.diversion_pct),
                  "start_interval": start, "duration_intervals": max(1, request.duration_min // 5),
                  "seed": int(request.seed)}
        with self._lock:
            if sum(j["status"] in ("queued", "running") for j in self._jobs.values()) >= MAX_PENDING:
                raise ImpactQueueFullError()
            if len(self._jobs) >= MAX_JOBS:
                for k in [k for k, j in self._jobs.items() if j["status"] in ("completed", "failed")][: MAX_JOBS // 4]:
                    del self._jobs[k]
            job_id = f"imp_{uuid.uuid4().hex[:12]}"
            job = {"job_id": job_id, "status": "queued", "request": kwargs, "requested_by": requested_by,
                   "submitted_at": time.time(), "started_at": None, "finished_at": None, "result": None,
                   "error": None, "synthetic": True, "result_type": "simulation", "limitations": [LIMITATION],
                   "poll": f"/api/v1/impact/diversions/{job_id}"}
            self._jobs[job_id] = job
        self._pool.submit(self._run, job_id)
        return self._public(job)

    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job["status"], job["started_at"] = "running", time.time()
        try:
            result = self._load_runner()(**job["request"])
            with self._lock:
                job["result"], job["status"] = result, "completed"
        except ValueError as exc:
            with self._lock:
                job["error"], job["status"] = {"code": "INVALID_DIVERSION", "message": str(exc)}, "failed"
        except Exception as exc:  # noqa: BLE001 - reported on the job, never raised into the worker
            with self._lock:
                job["error"] = {"code": "SIMULATION_FAILED", "message": f"{type(exc).__name__}: {exc}"}
                job["status"] = "failed"
        finally:
            with self._lock:
                job["finished_at"] = time.time()

    def _public(self, job: dict[str, Any]) -> dict[str, Any]:
        out = dict(job)
        out["request"] = dict(job["request"])
        return out

    def get(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise ImpactJobNotFoundError(job_id)
            return self._public(job)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{k: j[k] for k in ("job_id", "status", "request", "submitted_at", "finished_at")}
                    for j in sorted(self._jobs.values(), key=lambda j: -j["submitted_at"])]

    def pairs(self) -> dict[str, Any]:
        """The 70 matched diversion pairs already simulated by the experiments harness."""
        if self._pairs_cache is None:
            import pandas as pd

            path = Path(self.ctx.repo_root) / "experiments" / "phase2b" / "results" / "network_impact_pairs_results.csv"
            if not path.is_file():
                raise AppError(503, "RESULTS_UNAVAILABLE", "Matched-pair diversion results have not been produced yet.",
                               {"expected": path.relative_to(self.ctx.repo_root).as_posix()})
            df = pd.read_csv(path)
            self._pairs_cache = {
                "source": path.relative_to(self.ctx.repo_root).as_posix(),
                "n_rows": int(len(df)), "n_pairs": int(df["pair_id"].nunique()),
                "seeds": sorted(int(s) for s in df["seed"].unique()),
                "by_context": (df.groupby("incident_context")["delta_TSTT_veh_h"]
                               .agg(["count", "mean", "median", "min", "max"]).round(3).reset_index()
                               .to_dict("records")),
                "share_improving": round(float((df["delta_TSTT_veh_h"] < 0).mean()), 3),
                "rows": df.round(4).astype(object).where(df.notna(), None).to_dict("records"),
                "synthetic": True, "result_type": "simulation", "limitations": [LIMITATION],
            }
        return self._pairs_cache

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def assess(self, request: DiversionImpactRequest) -> dict[str, Any]:  # Phase 2A protocol name
        return self.submit(request)


def build_impact_service(ctx: Any) -> NetworkImpactServiceImpl:
    if not (Path(ctx.repo_root) / "experiments" / "phase2b" / "impact.py").is_file():
        raise FileNotFoundError("experiments/phase2b/impact.py")
    return NetworkImpactServiceImpl(ctx)
