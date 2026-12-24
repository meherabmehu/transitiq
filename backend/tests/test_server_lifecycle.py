"""Real server process: start uvicorn, check health, open an authenticated WebSocket, then shut
down gracefully and verify the shutdown sequence in the server log.

Windows: the server runs in its own process group (CREATE_NEW_PROCESS_GROUP) and receives
CTRL_BREAK_EVENT, which uvicorn handles as SIGBREAK (graceful shutdown). POSIX: SIGINT.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from tests.helpers import TOKENS, token_configs

BACKEND = Path(__file__).resolve().parents[1]
PYTHON = sys.executable


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str) -> tuple[int, dict]:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - local test server
        return response.status, json.loads(response.read())


def _log_records(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                records.append(json.loads(line))
            except ValueError:
                pass
    return records


def test_real_server_start_health_websocket_and_graceful_shutdown(tmp_path: Path) -> None:
    websockets = pytest.importorskip("websockets")
    port = _free_port()
    log_path = tmp_path / "server.log"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("TRANSITIQ_")}
    env.update({
        "PYTHONIOENCODING": "utf-8",
        "TRANSITIQ_ENVIRONMENT": "test",
        "TRANSITIQ_DATABASE_URL": f"sqlite:///{(tmp_path / 'lifecycle.db').as_posix()}",
        "TRANSITIQ_DB_AUTO_MIGRATE": "true",
        "TRANSITIQ_DATA_SERVICES_ENABLED": "false",
        "TRANSITIQ_LOG_FORMAT": "json",
        "TRANSITIQ_LOG_LEVEL": "INFO",
        "TRANSITIQ_AUTH_TOKENS": json.dumps([t.model_dump(mode="json") for t in token_configs()]),
    })
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            [PYTHON, "-X", "utf8", "-m", "uvicorn", "app.main:create_app", "--factory",
             "--host", "127.0.0.1", "--port", str(port), "--no-access-log",
             "--timeout-graceful-shutdown", "10"],
            cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT,
            creationflags=creationflags)
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 60
        health = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                pytest.fail("server exited early:\n" + log_path.read_text(errors="replace"))
            try:
                health = _get(f"{base}/api/v1/health/live")
                break
            except OSError:
                time.sleep(0.2)
        assert health is not None and health[0] == 200, log_path.read_text(errors="replace")
        ready_status, ready = _get(f"{base}/api/v1/health/ready")
        assert ready_status == 200, ready

        async def session() -> tuple[list[dict], int | None]:
            received: list[dict] = []
            async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws") as ws:
                received.append(json.loads(await ws.recv()))
                await ws.send(json.dumps({"type": "auth", "token": TOKENS["admin"]}))
                received.append(json.loads(await ws.recv()))
                await ws.send(json.dumps({"type": "subscribe", "channels": ["incidents"]}))
                received.append(json.loads(await ws.recv()))
                # graceful shutdown while the connection is open
                if os.name == "nt":
                    os.kill(proc.pid, signal.CTRL_BREAK_EVENT)
                else:
                    proc.send_signal(signal.SIGINT)
                try:
                    while True:
                        received.append(json.loads(await asyncio.wait_for(ws.recv(), 15)))
                except websockets.ConnectionClosed as closed:
                    return received, closed.rcvd.code if closed.rcvd else None

        t0 = time.monotonic()
        received, close_code = asyncio.run(session())
        exit_code = proc.wait(timeout=30)
        shutdown_s = time.monotonic() - t0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)

    assert [m["type"] for m in received[:3]] == ["connection.ack", "auth.ack",
                                                 "subscription.ack"]
    # uvicorn closes open WebSockets with 1012 (service restart) when it begins a graceful
    # shutdown, before the lifespan shutdown runs; close_all then finds them gone.
    assert close_code in (1001, 1012), close_code
    text = log_path.read_text(encoding="utf-8", errors="replace")
    records = _log_records(log_path)
    messages = [r.get("message") for r in records]
    assert "websocket authenticated" in messages
    # order: uvicorn "Shutting down" -> connection torn down (tasks cancelled, active 0)
    # -> lifespan shutdown: close_all (nothing left) -> "shutdown complete" (db disposed after
    # close_all in app.main.lifespan) -> "Application shutdown complete".
    ack_id = received[0]["payload"]["connection_id"]
    gone = next(r for r in records if r.get("message") == "websocket disconnected"
                and r.get("connection_id") == ack_id)
    assert gone.get("active") == 0
    closed = next(r for r in records if r.get("message") == "websocket connections closed")
    assert closed.get("closed") == 0 and closed.get("close_code") == 1001
    done = next(r for r in records if r.get("message") == "shutdown complete")
    assert done.get("websockets_closed") == 0
    order = [text.index(marker) for marker in (
        "Shutting down", '"websocket disconnected"', '"websocket connections closed"',
        '"shutdown complete"', "Application shutdown complete", "Finished server process")]
    assert order == sorted(order)
    assert "Application shutdown complete" in text
    assert "Finished server process" in text
    assert TOKENS["admin"] not in text
    assert "Traceback" not in text
    # uvicorn >= 0.29 re-raises the captured signal after a clean shutdown, so the exit code
    # is the signal's: 3 for SIGBREAK on Windows (C runtime), -SIGINT on POSIX.
    assert exit_code in ((3, 0) if os.name == "nt" else (-signal.SIGINT, 0, 130))
    assert shutdown_s < 20
    print(f"lifecycle: shutdown {shutdown_s:.2f}s exit={exit_code}")
