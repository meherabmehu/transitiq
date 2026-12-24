"""Request id, timing, body limit, timeout, rate limit, security headers, CORS."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from fastapi import Request
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.rate_limit import SlidingWindowRateLimiter
from app.main import create_app


def test_request_id_is_generated_and_safe_client_ids_are_echoed(client: TestClient) -> None:
    generated = client.get("/api/v1/health/live").headers["X-Request-ID"]
    assert len(generated) == 32
    echoed = client.get("/api/v1/health/live", headers={"X-Request-ID": "frontend-abc.123"})
    assert echoed.headers["X-Request-ID"] == "frontend-abc.123"
    unsafe = client.get("/api/v1/health/live", headers={"X-Request-ID": "bad id\r\nx" + "a" * 80})
    assert unsafe.headers["X-Request-ID"] != "bad id"
    assert len(unsafe.headers["X-Request-ID"]) == 32


def test_response_timing_header(client: TestClient) -> None:
    value = float(client.get("/api/v1/health/live").headers["X-Response-Time-Ms"])
    assert value >= 0


def test_body_limit_by_content_length(make_client: Callable[..., TestClient]) -> None:
    client = make_client(max_request_body_bytes=100)
    response = client.post("/api/v1/routes", content=b"x" * 101,
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert response.json()["error"]["details"]["max_bytes"] == 100


def test_body_limit_for_streamed_chunked_bodies(make_client: Callable[..., TestClient]) -> None:
    client = make_client(max_request_body_bytes=100)

    def chunks():
        for _ in range(5):
            yield b"y" * 40

    response = client.post("/api/v1/routes", content=chunks(),
                           headers={"Content-Type": "application/json"})
    assert "content-length" not in {k.lower() for k in response.request.headers}
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_body_within_limit_is_processed(make_client: Callable[..., TestClient]) -> None:
    client = make_client(max_request_body_bytes=10_000)
    response = client.post("/api/v1/routes", json={"origin": {"lat": 1, "lon": 2},
                                                   "destination": {"lat": 1, "lon": 3}})
    assert response.status_code == 501


def test_request_timeout_returns_504(make_settings: Callable[..., Settings]) -> None:
    app = create_app(make_settings(request_timeout_s=0.2))

    @app.get("/api/v1/_test/slow")
    async def slow() -> dict:
        await asyncio.sleep(3)
        return {"done": True}

    @app.get("/api/v1/_test/fast")
    async def fast() -> dict:
        return {"done": True}

    with TestClient(app) as client:
        response = client.get("/api/v1/_test/slow")
        assert response.status_code == 504
        error = response.json()["error"]
        assert error["code"] == "TIMEOUT"
        assert error["request_id"] == response.headers["X-Request-ID"]
        assert client.get("/api/v1/_test/fast").json() == {"done": True}


def test_rate_limit_returns_429_with_retry_after(make_client: Callable[..., TestClient]) -> None:
    client = make_client(rate_limit_requests=3, rate_limit_window_s=60)
    statuses = [client.get("/api/v1/system/services").status_code for _ in range(3)]
    assert statuses == [200, 200, 200]
    limited = client.get("/api/v1/system/services")
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"
    assert int(limited.headers["Retry-After"]) >= 1
    assert limited.headers["X-RateLimit-Remaining"] == "0"
    assert limited.headers["X-Request-ID"]
    # liveness probes are exempt so an orchestrator never sees a throttled probe
    assert client.get("/api/v1/health/live").status_code == 200
    assert client.get("/api/health").status_code == 200


def test_rate_limit_headers_on_allowed_requests(make_client: Callable[..., TestClient]) -> None:
    client = make_client(rate_limit_requests=5)
    response = client.get("/api/v1/system/services")
    assert response.headers["X-RateLimit-Limit"] == "5"
    assert response.headers["X-RateLimit-Remaining"] == "4"


def test_sliding_window_limiter_unit() -> None:
    now = [0.0]
    limiter = SlidingWindowRateLimiter(limit=2, window_s=10, clock=lambda: now[0])
    assert limiter.check("a").allowed and limiter.check("a").allowed
    blocked = limiter.check("a")
    assert not blocked.allowed and blocked.retry_after_s == 10
    assert limiter.check("b").allowed  # per client
    now[0] = 10.5
    assert limiter.check("a").allowed  # window slid


def test_limiter_bounds_tracked_clients() -> None:
    limiter = SlidingWindowRateLimiter(limit=5, window_s=60, max_clients=3, clock=lambda: 1.0)
    for key in "abcdef":
        limiter.check(key)
    assert limiter.tracked_clients == 3


def test_security_headers(client: TestClient) -> None:
    headers = client.get("/api/v1/health/live").headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert headers["Content-Security-Policy"].startswith("default-src 'none'")
    assert headers["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in headers
    docs = client.get("/api/v1/docs").headers
    assert "Content-Security-Policy" not in docs  # Swagger UI loads its own assets


def test_hsts_only_when_enabled(make_client: Callable[..., TestClient]) -> None:
    client = make_client(hsts_enabled=True)
    assert "max-age" in client.get("/api/v1/health/live").headers["Strict-Transport-Security"]


def test_cors_allows_configured_origin_only(make_client: Callable[..., TestClient]) -> None:
    client = make_client(cors_origins=["http://localhost:5173"])
    preflight = client.options(
        "/api/v1/routes",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "authorization,content-type"},
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"
    simple = client.get("/api/v1/health/live", headers={"Origin": "http://localhost:5173"})
    assert "X-Request-ID" in simple.headers["access-control-expose-headers"]
    denied = client.get("/api/v1/health/live", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in denied.headers
    bad_preflight = client.options(
        "/api/v1/routes",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert bad_preflight.status_code == 400


def test_metrics_record_real_requests(make_settings: Callable[..., Settings]) -> None:
    from tests.helpers import auth

    app = create_app(make_settings())

    @app.get("/api/v1/_test/state")
    def state(request: Request) -> dict:
        return {"request_id": request.state.request_id}

    with TestClient(app) as client:
        for _ in range(3):
            client.get("/api/v1/health/live")
        client.get("/api/v1/traffic")
        assert client.get("/api/v1/_test/state").json()["request_id"]
        snapshot = client.get("/api/v1/system/metrics", headers=auth("traffic_operator")).json()
    routes = {(r["method"], r["route"]): r for r in snapshot["routes"]}
    live = routes[("GET", "/api/v1/health/live")]
    assert live["count"] == 3 and live["latency_ms"]["samples"] == 3
    assert live["latency_ms"]["p95"] is not None
    assert routes[("GET", "/api/v1/traffic")]["errors_5xx"] == 1
    assert snapshot["requests"]["by_status"]["501"] == 1
    assert snapshot["requests"]["in_flight"] == 1  # the metrics request itself
    assert snapshot["websocket"]["active_connections"] == 0
    for name in ("routing_latency_ms", "prediction_latency_ms", "dataset_freshness_s"):
        assert snapshot["not_available"][name]["status"] == "not_available"


def test_frontend_pages_send_origin_referrer_for_map_tiles() -> None:
    from app.middleware.request_context import security_headers

    assert security_headers("/", hsts=False)["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert security_headers("/api/v1/traffic", hsts=False)["Referrer-Policy"] == "no-referrer"
