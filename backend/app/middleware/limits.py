"""Request body size limit, request timeout and rate limiting middleware."""

from __future__ import annotations

import asyncio
import logging
from typing import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import PayloadTooLargeError, error_response
from app.core.rate_limit import SlidingWindowRateLimiter

logger = logging.getLogger("transitiq.limits")


def _state_request_id(scope: Scope) -> str | None:
    return (scope.get("state") or {}).get("request_id")


class BodySizeLimitMiddleware:
    """Reject request bodies above ``max_bytes`` with 413 ``PAYLOAD_TOO_LARGE``.

    ``Content-Length`` is checked up front; chunked bodies are counted while streaming.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = -1
                if declared < 0 or declared > self.max_bytes:
                    await self._reject(scope, receive, send)
                    return
                break

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise PayloadTooLargeError(self.max_bytes)
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except PayloadTooLargeError:
            if response_started:
                raise
            await self._reject(scope, receive, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = error_response(
            413,
            "PAYLOAD_TOO_LARGE",
            f"Request body exceeds {self.max_bytes} bytes.",
            {"max_bytes": self.max_bytes},
            _state_request_id(scope),
            headers={"Connection": "close"},
        )
        await response(scope, receive, send)


class TimeoutMiddleware:
    """Answer 504 ``TIMEOUT`` if no response has started within ``timeout_s``.

    The handler task is cancelled in the background. A synchronous endpoint running in the
    thread pool cannot be interrupted: its thread finishes, but its response is discarded.
    Requires the asyncio event loop (Uvicorn's default and the TestClient's).
    """

    def __init__(self, app: ASGIApp, timeout_s: float) -> None:
        self.app = app
        self.timeout_s = timeout_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = {"started": False, "timed_out": False}

        async def guarded_send(message: Message) -> None:
            if state["timed_out"]:
                return
            if message["type"] == "http.response.start":
                state["started"] = True
            await send(message)

        task = asyncio.ensure_future(self.app(scope, receive, guarded_send))
        try:
            done, _ = await asyncio.wait({task}, timeout=self.timeout_s)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if task in done:
            task.result()
            return
        if state["started"]:
            # The response is already streaming; it cannot be replaced by a 504.
            await task
            return
        state["timed_out"] = True
        task.cancel()
        task.add_done_callback(_consume_result)
        logger.warning(
            "request timed out",
            extra={"path": scope.get("path"), "timeout_s": self.timeout_s},
        )
        response = error_response(
            504,
            "TIMEOUT",
            f"The request did not complete within {self.timeout_s:g} s.",
            {"timeout_s": self.timeout_s},
            _state_request_id(scope),
        )
        await response(scope, receive, send)


def _consume_result(task: "asyncio.Future[None]") -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.debug("timed-out request task ended with an exception")


class RateLimitMiddleware:
    """Per-client sliding-window limit (``429 RATE_LIMITED`` with ``Retry-After``)."""

    def __init__(
        self,
        app: ASGIApp,
        limiter: SlidingWindowRateLimiter,
        exempt_paths: Iterable[str] = (),
        trust_forwarded_for: bool = False,
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.exempt_paths = frozenset(exempt_paths)
        self.trust_forwarded_for = trust_forwarded_for

    def client_key(self, scope: Scope) -> str:
        if self.trust_forwarded_for:
            for name, value in scope.get("headers", []):
                if name == b"x-forwarded-for":
                    first = value.decode("latin-1").split(",")[0].strip()
                    if first:
                        return first[:64]
        client = scope.get("client")
        return client[0] if client else "unknown"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") == "OPTIONS"
            or scope.get("path") in self.exempt_paths
        ):
            await self.app(scope, receive, send)
            return
        decision = self.limiter.check(self.client_key(scope))
        rate_headers = {
            "X-RateLimit-Limit": str(decision.limit),
            "X-RateLimit-Remaining": str(decision.remaining),
            "X-RateLimit-Reset": str(decision.reset_after_s),
        }
        if not decision.allowed:
            response = error_response(
                429,
                "RATE_LIMITED",
                "Too many requests. Retry after the indicated number of seconds.",
                {"limit": decision.limit, "window_s": self.limiter.window_s,
                 "retry_after_s": decision.retry_after_s},
                _state_request_id(scope),
                headers={**rate_headers, "Retry-After": str(decision.retry_after_s)},
            )
            await response(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend((k.lower().encode(), v.encode()) for k, v in rate_headers.items())
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
