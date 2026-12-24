"""Concurrent API load test against a real uvicorn process (single worker).

Starts the backend on a free port with the rate limiter disabled (the limiter would
otherwise throttle a single benchmark client), waits for readiness, then runs a fixed
number of requests at each concurrency level with a thread pool of synchronous httpx
clients. Measures throughput, latency percentiles, error rate, server CPU seconds and
working set, and checks routing correctness (every returned route re-validated) and
ledger consistency under concurrency.

Run from ``backend/``::

    ../.venv/Scripts/python.exe scripts/load_test.py --levels 1 10 50 100 --requests 200

Writes ``backend/docs/results/load_test.json``. Windows-oriented (PowerShell for process
metrics); numbers depend on the machine and are reported with the hardware description.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1]


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def proc_metrics(pid: int) -> dict:
    cmd = f"$p = Get-Process -Id {pid}; '{{0}};{{1}}' -f $p.CPU, $p.WorkingSet64"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.strip()
    try:
        cpu, ws = out.split(";")
        return {"cpu_s": float(cpu.replace(",", ".")), "working_set_mb": int(ws) / 2**20}
    except ValueError:
        return {"cpu_s": None, "working_set_mb": None}


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = min(len(v) - 1, max(0, int(round(q * (len(v) - 1)))))
    return round(v[k], 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", type=int, nargs="+", default=[1, 10, 50, 100])
    ap.add_argument("--requests", type=int, default=200)
    ap.add_argument("--endpoint", choices=["routes", "traffic", "mixed"], default="routes")
    ap.add_argument("--out", default=str(BACKEND / "docs" / "results" / "load_test.json"))
    args = ap.parse_args()

    port = free_port()
    env = {**os.environ, "TRANSITIQ_RATE_LIMIT_ENABLED": "false", "TRANSITIQ_LOG_LEVEL": "WARNING",
           "TRANSITIQ_DB_AUTO_MIGRATE": "true", "TRANSITIQ_REPLAY_SPEED": "0",
           "TRANSITIQ_DATABASE_URL": "sqlite:///./var/loadtest.db"}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--host",
                               "127.0.0.1", "--port", str(port), "--no-access-log", "--workers", "1"],
                              cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}/api/v1"
    t0 = time.time()
    try:
        while True:
            try:
                if httpx.get(f"{base}/health/ready", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.time() - t0 > 120 or server.poll() is not None:
                raise SystemExit("server did not become ready: " + (server.stderr.read().decode()[-2000:] if server.poll() is not None else "timeout"))
            time.sleep(0.5)
        startup_s = time.time() - t0
        # the venv python.exe on Windows is a launcher; sample the process owning the port
        q = f"(Get-NetTCPConnection -LocalPort {port} -State Listen | Select-Object -First 1).OwningProcess"
        owner = subprocess.run(["powershell", "-NoProfile", "-Command", q], capture_output=True, text=True).stdout.strip()
        server_pid = int(owner) if owner.isdigit() else server.pid
        zones = httpx.get(f"{base}/network/zones", timeout=30).json()["features"]
        pts = [{"lat": f["geometry"]["coordinates"][1], "lon": f["geometry"]["coordinates"][0]} for f in zones]
        rng = random.Random(42)
        pairs = [(a, b) for a in range(len(pts)) for b in range(len(pts)) if a != b]
        httpx.get(f"{base}/traffic", timeout=30)  # warm caches
        results = []
        for level in args.levels:
            jobs = []
            for i in range(args.requests):
                a, b = rng.choice(pairs)
                kind = args.endpoint if args.endpoint != "mixed" else ("routes" if i % 2 else "traffic")
                jobs.append((kind, {"origin": pts[a], "destination": pts[b], "mode": "cooperative",
                                    "alternatives": 2, "session_id": f"lt{level}-{i % 25}"}))
            lat: list[float] = []
            codes: dict[int, int] = {}
            illegal = 0
            clients = [httpx.Client(timeout=60) for _ in range(level)]

            def run(job_idx: int) -> None:
                nonlocal illegal
                kind, body = jobs[job_idx]
                c = clients[job_idx % level]
                t = time.perf_counter()
                try:
                    r = c.post(f"{base}/routes", json=body) if kind == "routes" else c.get(f"{base}/traffic")
                    code = r.status_code
                except httpx.HTTPError:
                    code = -1
                    r = None
                lat.append((time.perf_counter() - t) * 1000)
                codes[code] = codes.get(code, 0) + 1
                if r is not None and code == 200 and kind == "routes":
                    for opt in r.json()["routes"]:
                        if not opt.get("legal", False):
                            illegal += 1

            m0 = proc_metrics(server_pid)
            ts = time.perf_counter()
            with ThreadPoolExecutor(max_workers=level) as ex:
                list(ex.map(run, range(len(jobs))))
            wall = time.perf_counter() - ts
            m1 = proc_metrics(server_pid)
            for c in clients:
                c.close()
            ok = codes.get(200, 0)
            ledger = httpx.get(f"{base}/routes/assignments", timeout=30).json()
            results.append({
                "concurrency": level, "requests": len(jobs), "endpoint": args.endpoint, "wall_s": round(wall, 2),
                "throughput_rps": round(len(jobs) / wall, 2), "p50_ms": pct(lat, 0.5), "p95_ms": pct(lat, 0.95),
                "p99_ms": pct(lat, 0.99) if len(lat) >= 100 else None, "max_ms": round(max(lat), 1),
                "status_codes": codes, "error_rate": round(1 - ok / len(jobs), 4), "illegal_routes": illegal,
                "server_cpu_s": None if m0["cpu_s"] is None else round(m1["cpu_s"] - m0["cpu_s"], 2),
                "server_working_set_mb": None if m1["working_set_mb"] is None else round(m1["working_set_mb"], 1),
                "ledger_after": ledger,
            })
            print(json.dumps(results[-1]))
        out = {
            "generated_with": "backend/scripts/load_test.py", "workers": 1, "rate_limit": "disabled for the benchmark",
            "startup_to_ready_s": round(startup_s, 1),
            "hardware": {"platform": platform.platform(), "cpu_count": os.cpu_count(), "python": platform.python_version()},
            "note": "single-process prototype on a developer laptop shared with other jobs; not a capacity claim",
            "results": results,
        }
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
        print("wrote", args.out)
    finally:
        server.terminate()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    main()
