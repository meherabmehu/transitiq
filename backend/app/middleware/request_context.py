"""Outermost HTTP middleware: request id, timing, access log, metrics, security headers.

It also converts any exception that escapes the application into the standard 500
envelope (without internals), so every response carries the request id and headers.
"""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import SAFE_INTERNAL_MESSAGE, error_response
from app.core.logging import request_id_var
from app.core.metrics import MetricsRegistry

logger = logging.getLogger("transitiq.access")

REQUEST_ID_HEADER = "X-Request-ID"
TIMING_HEADER = "X-Response-Time-Ms"
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

_DOCS_SUFFIXES = ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")


def resolve_request_id(raw: str | None) -> str:
    """Accept a safe client-supplied id, otherwise generate one."""
    if raw and _SAFE_REQUEST_ID.match(raw):
        return raw
    return uuid.uuid4().hex


def route_template(scope: Scope, labels: dict[int, str] | None = None) -> str:
    """Low-cardinality route label for metrics (the route template, never the raw path)."""
    route = scope.get("route")
    if route is None:
        return "<unmatched>"
    if labels and id(route) in labels:
        return labels[id(route)]
    return getattr(route, "path_format", None) or getattr(route, "path", None) or "<unmatched>"


def build_route_labels(routes: object) -> dict[int, str]:
    """Map each route object to its full template (including router prefixes)."""
    from fastapi.routing import iter_route_contexts

    labels: dict[int, str] = {}
    for context in iter_route_contexts(routes):  # type: ignore[arg-type]
        template = context.path_format or context.path
        if template:
            labels.setdefault(id(context.original_route), template)
    return labels


# Same-origin scripts only. MapLibre needs blob: workers and inline style attributes; the optional
# OpenStreetMap raster basemap is the only third-party origin (the app works without it).
FRONTEND_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https://tile.openstreetmap.org; worker-src 'self' blob:; "
    "child-src blob:; connect-src 'self' ws: wss: https://tile.openstreetmap.org; "
    "font-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
)


def security_headers(path: str, hsts: bool) -> dict[str, str]:
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-site",
        "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
    }
    if not path.startswith("/api"):
        # The bundled web application (served from frontend/dist when it is built).
        headers["Content-Security-Policy"] = FRONTEND_CSP
        # OpenStreetMap's tile usage policy requires browser requests to carry a Referer;
        # without one the tile servers may answer "Access blocked". Send the origin only
        # (never paths or query strings) on cross-origin requests from the pages.
        headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    elif not path.endswith(_DOCS_SUFFIXES):
        # API responses are JSON: forbid everything. The interactive docs load their own assets.
        headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    if hsts:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers


class RequestContextMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        metrics: MetricsRegistry,
        hsts: bool = False,
        route_labels: dict[int, str] | None = None,
    ) -> None:
        self.app = app
        self.metrics = metrics
        self.hsts = hsts
        self.route_labels = route_labels if route_labels is not None else {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_id = None
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                raw_id = value.decode("latin-1")
                break
        request_id = resolve_request_id(raw_id)
        scope.setdefault("state", {})["request_id"] = request_id
        token = request_id_var.set(request_id)
        path = scope.get("path", "")
        method = scope.get("method", "")
        started = time.perf_counter()
        status_holder = {"status": 500, "started": False}
        extra_headers = security_headers(path, self.hsts)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                status_holder["started"] = True
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                headers[TIMING_HEADER] = f"{(time.perf_counter() - started) * 1000:.2f}"
                for key, value in extra_headers.items():
                    if key not in headers:
                        headers[key] = value
                if path.startswith("/api") and "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        self.metrics.request_started()
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            logger.error(
                "unhandled exception",
                exc_info=(type(exc), exc, exc.__traceback__),
                extra={"method": method, "path": path},
            )
            if status_holder["started"]:
                raise
            response = error_response(500, "INTERNAL_ERROR", SAFE_INTERNAL_MESSAGE, None, request_id)
            await response(scope, receive, send_wrapper)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            status = int(status_holder["status"])
            label = route_template(scope, self.route_labels)
            self.metrics.request_finished(method, label, status, duration_ms)
            if status in (501, 503) or 400 <= status < 500:
                level = logging.WARNING if status >= 500 else logging.INFO
            else:
                level = logging.ERROR if status >= 500 else logging.INFO
            logger.log(
                level,
                "request completed",
                extra={
                    "method": method,
                    "path": path,
                    "route": label,
                    "status": status,
                    "duration_ms": round(duration_ms, 2),
                    "client": _client_host(scope),
                },
            )
            request_id_var.reset(token)


def _client_host(scope: Scope) -> str | None:
    client = scope.get("client")
    return client[0] if client else None
