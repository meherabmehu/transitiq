"""Concurrent API load test against a real uvicorn process (single worker).

Starts the backend on a free port with the rate limiter disabled (the limiter would
otherwise throttle a single benchmark client) and the replay clock in real time (one
5-minute interval per 300 s, as in live use),
waits for readiness, then for each concurrency level:

* runs a fixed number of requests drawn from a weighted mix of frontend calls (network
  GeoJSON, traffic state and summary, route recommendation, alternatives, predictions,
  alerts, network health, utilization, simulation status, and diversion-impact job
  submission by an operator, whose bounded queue is expected to answer 429 when full);
* keeps ``min(level, --ws-max)`` WebSocket clients subscribed to ``traffic`` during the level;
* afterwards, a WebSocket phase speeds the replay clock up (admin call) and keeps
  ``--ws-phase-clients`` subscribers open, counting ``traffic.updated`` frames and their
  delivery delay;
* records per-endpoint latency percentiles, status codes, timeouts, server CPU seconds and
  working set, route legality (every returned route must be legal) and ledger state.

A cold pass (fresh process caches, unique origin-destination pairs) and a warm pass (the
same pairs again) at concurrency 1 measure cache effectiveness for route planning.

Run from ``backend/``::

    ../.venv/Scripts/python.exe scripts/load_test.py --levels 1 10 50 100 --requests 300

Writes ``backend/docs/results/load_test.json``. Windows-oriented (PowerShell for process
metrics); numbers depend on the machine and are reported with the hardware description.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import secrets
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1]
MIX = [  # (name, weight)
    ("network", 3), ("traffic", 18), ("traffic_summary", 8), ("routes", 22), ("alternatives", 10),
    ("predictions", 10), ("alerts", 10), ("network_health", 5), ("utilization", 5), ("simulation_status", 7),
    ("impact_submit", 2),
]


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


def stats(values: list[float]) -> dict:
    return {"n": len(values), "p50_ms": pct(values, 0.5), "p95_ms": pct(values, 0.95),
            "p99_ms": pct(values, 0.99) if len(values) >= 100 else None,
            "max_ms": round(max(values), 1) if values else None}


class WsProbe(threading.Thread):
    """One anonymous WebSocket client subscribed to ``traffic``; counts traffic.updated frames."""

    def __init__(self, url: str) -> None:
        super().__init__(daemon=True)
        self.url, self.frames, self.delays_ms, self.error = url, 0, [], None
        self.stop = threading.Event()
        self.ready = threading.Event()

    def run(self) -> None:
        from websockets.sync.client import connect

        try:
            with connect(self.url, open_timeout=15, max_size=2**22) as ws:
                ws.recv(timeout=15)  # connection.ack
                ws.send(json.dumps({"type": "subscribe", "channels": ["traffic"]}))
                self.ready.set()
                while not self.stop.is_set():
                    try:
                        msg = json.loads(ws.recv(timeout=1.0))
                    except TimeoutError:
                        continue
                    if msg.get("type") == "traffic.updated":
                        self.frames += 1
                        sent = datetime.fromisoformat(msg["emitted_at"])
                        self.delays_ms.append((datetime.now(sent.tzinfo) - sent).total_seconds() * 1000)
        except Exception as exc:  # noqa: BLE001 - reported
            self.error = f"{type(exc).__name__}: {exc}"
            self.ready.set()


def free_memory_mb() -> float | None:
    """Free physical memory on Windows (None elsewhere or on failure)."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return round(int(out) / 1024, 1)
    except Exception:
        return None


def server_tail(n: int = 3000) -> str:
    path = BACKEND / "var" / "loadtest_server.log"
    try:
        return path.read_bytes()[-n:].decode("utf-8", "replace")
    except OSError:
        return ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", type=int, nargs="+", default=[1, 10, 50, 100])
    ap.add_argument("--requests", type=int, default=300)
    ap.add_argument("--ws-max", type=int, default=50, help="WebSocket clients kept open during each HTTP level")
    ap.add_argument("--ws-phase-clients", type=int, default=90)
    ap.add_argument("--ws-phase-s", type=float, default=30.0)
    ap.add_argument("--ws-phase-interval-s", type=float, default=2.0,
                    help="wall seconds per replayed interval during the WebSocket phase (live cadence is 300 s)")
    ap.add_argument("--timeout-s", type=float, default=60.0)
    ap.add_argument("--out", default=str(BACKEND / "docs" / "results" / "load_test.json"))
    args = ap.parse_args()

    port = free_port()
    op_token = secrets.token_urlsafe(32)
    admin_token = secrets.token_urlsafe(32)
    tokens = [{"name": "loadtest-operator", "role": "traffic_operator",
               "sha256": hashlib.sha256(op_token.encode()).hexdigest()},
              {"name": "loadtest-admin", "role": "admin", "sha256": hashlib.sha256(admin_token.encode()).hexdigest()}]
    env = {**os.environ, "TRANSITIQ_RATE_LIMIT_ENABLED": "false", "TRANSITIQ_LOG_LEVEL": "WARNING",
           "TRANSITIQ_DB_AUTO_MIGRATE": "true", "TRANSITIQ_REPLAY_SPEED": "1.0",
           "TRANSITIQ_DATABASE_URL": "sqlite:///./var/loadtest.db", "TRANSITIQ_AUTH_TOKENS": json.dumps(tokens),
           "TRANSITIQ_WS_MAX_ANONYMOUS_PER_IP": "500", "TRANSITIQ_WS_BROADCAST_POLL_S": "0.5"}
    # server stderr goes to a file (backend/var is git-ignored): an undrained pipe can stall the server,
    # and the file keeps the reason if the server exits during a level
    log_path = BACKEND / "var" / "loadtest_server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    server_log = open(log_path, "wb")
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--host",
                               "127.0.0.1", "--port", str(port), "--no-access-log", "--workers", "1"],
                              cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=server_log)
    base = f"http://127.0.0.1:{port}/api/v1"
    ws_url = f"ws://127.0.0.1:{port}/api/v1/ws"
    op = {"Authorization": f"Bearer {op_token}"}
    admin = {"Authorization": f"Bearer {admin_token}"}
    t0 = time.time()
    try:
        while True:
            try:
                if httpx.get(f"{base}/health/ready", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.time() - t0 > 180 or server.poll() is not None:
                raise SystemExit("server did not become ready: " + (server_tail() if server.poll() is not None else "timeout"))
            time.sleep(0.5)
        startup_s = time.time() - t0
        # the venv python.exe on Windows is a launcher; sample the process owning the port
        q = f"(Get-NetTCPConnection -LocalPort {port} -State Listen | Select-Object -First 1).OwningProcess"
        owner = subprocess.run(["powershell", "-NoProfile", "-Command", q], capture_output=True, text=True).stdout.strip()
        if not owner.isdigit():  # fallback: the interpreter started by the launcher
            q = (f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={server.pid}' "
                 f"| Select-Object -First 1).ProcessId")
            owner = subprocess.run(["powershell", "-NoProfile", "-Command", q], capture_output=True,
                                   text=True).stdout.strip()
        server_pid = int(owner) if owner.isdigit() else server.pid
        services = httpx.get(f"{base}/system/services", timeout=30).json()
        zones = httpx.get(f"{base}/network/zones", timeout=30).json()["features"]
        roads = [f["id"] for f in httpx.get(f"{base}/network?scope=sim", timeout=60).json()["features"]]
        pts = [{"lat": f["geometry"]["coordinates"][1], "lon": f["geometry"]["coordinates"][0]} for f in zones]
        rng = random.Random(42)
        pairs = [(a, b) for a in range(len(pts)) for b in range(len(pts)) if a != b]
        rng.shuffle(pairs)

        def call(c: httpx.Client, kind: str, i: int, pair=None) -> httpx.Response:
            a, b = pair or pairs[i % len(pairs)]
            trip = {"origin": pts[a], "destination": pts[b]}
            if kind == "network":
                return c.get(f"{base}/network?scope=sim")
            if kind == "traffic":
                return c.get(f"{base}/traffic")
            if kind == "traffic_summary":
                return c.get(f"{base}/traffic/summary")
            if kind == "routes":
                return c.post(f"{base}/routes", json={**trip, "mode": "cooperative", "alternatives": 2,
                                                      "session_id": f"lt-{i % 40}"})
            if kind == "alternatives":
                return c.post(f"{base}/routes/alternatives", json={**trip, "max_alternatives": 3})
            if kind == "predictions":
                return c.get(f"{base}/predictions?horizon_min={(5, 15, 30)[i % 3]}")
            if kind == "alerts":
                return c.get(f"{base}/alerts")
            if kind == "network_health":
                return c.get(f"{base}/analytics/network-health")
            if kind == "utilization":
                return c.get(f"{base}/analytics/utilization?limit=10")
            if kind == "simulation_status":
                return c.get(f"{base}/simulation/status")
            if kind == "impact_submit":
                return c.post(f"{base}/impact/diversions", headers=op,
                              json={"source_road_id": roads[i % len(roads)], "diversion_pct": 20, "duration_min": 30})
            raise ValueError(kind)

        # ---- cold vs warm route planning at concurrency 1 --------------------------------------------------
        cache = {}
        with httpx.Client(timeout=args.timeout_s) as c:
            sample = pairs[:40]
            for label in ("cold", "warm"):
                lat = []
                for j, pr in enumerate(sample):
                    t = time.perf_counter()
                    r = call(c, "routes", j, pr)
                    lat.append((time.perf_counter() - t) * 1000)
                    assert r.status_code in (200, 422), r.text[:300]
                cache[label] = stats(lat)

        names, weights = zip(*MIX)
        results = []
        for level in args.levels:
            jobs = [rng.choices(names, weights)[0] for _ in range(args.requests)]
            per: dict[str, list[float]] = {}
            codes: dict[str, dict[str, int]] = {}
            timeouts = 0
            illegal = 0
            lock = threading.Lock()
            clients = [httpx.Client(timeout=args.timeout_s) for _ in range(level)]
            probes = [WsProbe(ws_url) for _ in range(min(level, args.ws_max))]
            for p in probes:
                p.start()
            for p in probes:
                p.ready.wait(20)

            def run(i: int) -> None:
                nonlocal illegal, timeouts
                kind = jobs[i]
                t = time.perf_counter()
                try:
                    r = call(clients[i % level], kind, i + level * 1000)
                    code = str(r.status_code)
                except httpx.TimeoutException:
                    r, code = None, "timeout"
                except httpx.HTTPError as exc:
                    r, code = None, type(exc).__name__
                dt = (time.perf_counter() - t) * 1000
                bad = 0
                if r is not None and r.status_code == 200 and kind in ("routes", "alternatives"):
                    bad = sum(1 for o in r.json().get("routes", []) if not o.get("legal", False))
                with lock:
                    per.setdefault(kind, []).append(dt)
                    codes.setdefault(kind, {})[code] = codes.setdefault(kind, {}).get(code, 0) + 1
                    timeouts += code == "timeout"
                    illegal += bad

            free_mb_before = free_memory_mb()
            m0 = proc_metrics(server_pid)
            ts = time.perf_counter()
            with ThreadPoolExecutor(max_workers=level) as ex:
                list(ex.map(run, range(len(jobs))))
            wall = time.perf_counter() - ts
            m1 = proc_metrics(server_pid)
            for p in probes:
                p.stop.set()
            for p in probes:
                p.join(5)
            for c in clients:
                c.close()
            all_lat = [x for v in per.values() for x in v]
            if server.poll() is not None:  # the server process ended during this level: record it and stop
                results.append({"concurrency": level, "requests": len(jobs), "server_exited": True,
                                "server_exit_code": server.returncode, "server_log_tail": server_tail(),
                                "completed_requests": sum(n for cs in codes.values() for c, n in cs.items() if c == "200"),
                                "status_codes": {k: dict(v) for k, v in codes.items()},
                                "free_memory_mb_before_level": free_mb_before})
                print(json.dumps(results[-1]))
                break
            # 200 everywhere except the bounded impact queue (202 accepted / 429 full are both correct answers)
            unexpected = sum(n for k, cs in codes.items() for code, n in cs.items()
                             if not (code == "200" or (k == "impact_submit" and code in ("202", "429"))))
            ledger = httpx.get(f"{base}/routes/assignments", timeout=30).json()
            expected_frames = wall / 300.0  # real-time replay during the HTTP levels
            results.append({
                "concurrency": level, "requests": len(jobs), "wall_s": round(wall, 2),
                "throughput_rps": round(len(jobs) / wall, 2), **stats(all_lat),
                "unexpected_status_rate": round(unexpected / len(jobs), 4), "timeouts": timeouts,
                "illegal_routes": illegal,
                "per_endpoint": {k: {**stats(v), "status_codes": codes.get(k, {})} for k, v in sorted(per.items())},
                "server_cpu_s": None if m0["cpu_s"] is None else round(m1["cpu_s"] - m0["cpu_s"], 2),
                "server_cpu_utilization_of_one_core": None if m0["cpu_s"] is None
                else round((m1["cpu_s"] - m0["cpu_s"]) / wall, 2),
                "server_working_set_mb": None if m1["working_set_mb"] is None else round(m1["working_set_mb"], 1),
                "websocket": {"clients": len(probes), "errors": [p.error for p in probes if p.error][:5],
                              "frames_expected_per_client": round(expected_frames, 1),
                              "frames_received_mean": round(sum(p.frames for p in probes) / max(1, len(probes)), 1),
                              "frames_received_min": min((p.frames for p in probes), default=0),
                              "delivery_delay": stats([d for p in probes for d in p.delays_ms])},
                "ledger_after": ledger,
            })
            print(json.dumps({k: v for k, v in results[-1].items() if k not in ("per_endpoint", "ledger_after")}))
        # ---- WebSocket delivery phase: fast replay, many subscribers ---------------------------------------
        if server.poll() is not None:
            write_out(args, startup_s, cache, None, services, results)
            return
        speed = 300.0 / args.ws_phase_interval_s
        httpx.post(f"{base}/traffic/replay", headers=admin, timeout=30,
                   params={"timestamp": "2026-09-28T08:00:00+06:00", "speed": speed}).raise_for_status()
        probes = [WsProbe(ws_url) for _ in range(args.ws_phase_clients)]
        for p in probes:
            p.start()
        for p in probes:
            p.ready.wait(30)
        m0 = proc_metrics(server_pid)
        time.sleep(args.ws_phase_s)
        m1 = proc_metrics(server_pid)
        for p in probes:
            p.stop.set()
        for p in probes:
            p.join(5)
        ws_phase = {"clients": len(probes), "duration_s": args.ws_phase_s, "replay_interval_s": args.ws_phase_interval_s,
                    "connect_errors": sum(1 for p in probes if p.error), "errors": [p.error for p in probes if p.error][:5],
                    "frames_expected_per_client": round(args.ws_phase_s / args.ws_phase_interval_s, 1),
                    "frames_received_mean": round(sum(p.frames for p in probes) / max(1, len(probes)), 1),
                    "frames_received_min": min((p.frames for p in probes), default=0),
                    "delivery_delay": stats([d for p in probes for d in p.delays_ms]),
                    "server_cpu_s": None if m0["cpu_s"] is None else round(m1["cpu_s"] - m0["cpu_s"], 2),
                    "server_working_set_mb": None if m1["working_set_mb"] is None else round(m1["working_set_mb"], 1)}
        print(json.dumps({"websocket_phase": ws_phase}))
        write_out(args, startup_s, cache, ws_phase, services, results)
    finally:
        server.terminate()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()
        server_log.close()


def write_out(args, startup_s, cache, ws_phase, services, results) -> None:
    """Write the results JSON (also when a level ended with the server exiting)."""
    out = {
        "generated_with": "backend/scripts/load_test.py", "workers": 1, "rate_limit": "disabled for the benchmark",
        "startup_to_ready_s": round(startup_s, 1), "mix": dict(MIX),
        "replay": "real time (1 interval per 300 s) during the HTTP levels", "route_cache": cache,
        "websocket_phase": ws_phase,
        "services": services,
        "hardware": {"platform": platform.platform(), "cpu_count": os.cpu_count(), "python": platform.python_version()},
        "note": "single-process prototype on a developer laptop shared with other jobs; latencies include the "
                "client threads on the same machine; not a capacity claim beyond the tested workload",
        "results": results,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
