"""WebSocket connection manager: authentication, channel authorization, limits, heartbeat.

Connection lifecycle
--------------------
1. Origin check (same allow-list as CORS; non-browser clients without ``Origin`` pass).
2. ``accept``; global connection cap and per-client-IP cap for anonymous connections.
3. ``connection.ack`` is sent at once. The connection starts **anonymous** (public role),
   which is enough for the public channels (see ``app/realtime/permissions.py``).
4. To read protected channels the client sends ``{"type": "auth", "token": "..."}`` as its
   **first** message, within ``TRANSITIQ_WS_AUTH_TIMEOUT_S`` (default 5 s). Tokens are
   never accepted in the URL (query strings end up in access logs) and are never logged or
   echoed. A failed authentication closes the connection with **4401**. A connection opened
   on a protected channel path (e.g. ``/ws/emergency``) that does not authenticate in time
   is closed with **4408**; one that authenticates with an insufficient role gets **4403**.
5. Authenticated sessions expire after ``TRANSITIQ_WS_SESSION_MAX_AGE_S``; the client may
   re-authenticate at any time with another ``auth`` message, otherwise it is closed 4401.
6. ``subscribe`` to a channel the principal may not read returns an ``error`` event
   (``UNAUTHORIZED`` for anonymous, ``FORBIDDEN`` for an insufficient role); the connection
   stays open and keeps its other subscriptions.
7. Heartbeat events every ``ws_heartbeat_interval_s``; a client that sends nothing for
   ``TRANSITIQ_WS_IDLE_TIMEOUT_S`` is closed with **4408** (clients reply to heartbeats with
   ``{"type": "ping"}``). A slow consumer whose send queue stays full is closed with 1013.

Close codes: 1000 normal, 1001 server shutdown, 1003 binary frames, 1008 policy (origin,
message rate, auth message out of order), 1009 message too big, 1013 connection limits or
slow consumer, 4401 invalid / expired credentials or auth not configured, 4403 role not
allowed for the requested channel path, 4408 authentication or idle timeout.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from app.core.config import Settings
from app.core.metrics import MetricsRegistry
from app.core.security import ANONYMOUS, Principal, TokenAuthenticator, authenticate_token
from app.realtime import permissions
from app.realtime.events import Channel, EventEnvelope, EventType, control_event
from app.realtime.protocol import (
    AuthMessage,
    PingMessage,
    ProtocolError,
    SubscribeMessage,
    parse_client_message,
)
from app.realtime.settings import RealtimeSettings

logger = logging.getLogger("transitiq.realtime")

CLOSE_NORMAL = 1000
CLOSE_GOING_AWAY = 1001
CLOSE_UNSUPPORTED_DATA = 1003
CLOSE_POLICY_VIOLATION = 1008
CLOSE_MESSAGE_TOO_BIG = 1009
CLOSE_TRY_AGAIN_LATER = 1013
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_TIMEOUT = 4408


def origin_allowed(origin: str | None, allowed: list[str], host: str | None = None) -> bool:
    """Browsers always send Origin; non-browser clients may omit it (allowed).

    Same-origin pages are always allowed: when the backend serves the built web app itself, the
    page's Origin host equals the request's Host header, and that origin need not be listed in
    the CORS origins. Other origins must be listed.
    """
    if origin is None:
        return True
    if "*" in allowed:
        return True
    if origin.rstrip("/") in allowed:
        return True
    if host:
        from urllib.parse import urlsplit

        parts = urlsplit(origin)
        return parts.scheme in ("http", "https") and parts.netloc.lower() == host.strip().lower()
    return False


@dataclass(eq=False)
class ClientConnection:
    websocket: WebSocket
    queue: asyncio.Queue[Any]
    client_ip: str = "unknown"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    principal: Principal = ANONYMOUS
    channels: set[Channel] = field(default_factory=set)
    pending_channels: set[Channel] = field(default_factory=set)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    connected_at: float = field(default_factory=time.monotonic)
    authenticated_at: float | None = None
    last_seen: float = field(default_factory=time.monotonic)
    messages_received: int = 0
    message_times: deque[float] = field(default_factory=deque)
    consecutive_drops: int = 0
    closing: bool = False
    close_code: int | None = None
    stopped: asyncio.Event = field(default_factory=asyncio.Event)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class ConnectionManager:
    def __init__(self, settings: Settings, metrics: MetricsRegistry,
                 authenticator: TokenAuthenticator | None = None,
                 realtime: RealtimeSettings | None = None) -> None:
        self.settings = settings
        self.metrics = metrics
        self.authenticator = authenticator
        self.realtime = realtime or RealtimeSettings()
        self._connections: dict[str, ClientConnection] = {}
        self._closing = False
        self.auth_failures = 0

    @property
    def active_count(self) -> int:
        return len(self._connections)

    def subscriber_count(self, channel: Channel) -> int:
        return sum(1 for c in self._connections.values() if channel in c.channels)

    def stats(self) -> dict[str, Any]:
        conns = list(self._connections.values())
        return {
            "active": len(conns),
            "authenticated": sum(1 for c in conns if c.principal.is_authenticated),
            "auth_failures": self.auth_failures,
            "subscribers": {c.value: self.subscriber_count(c) for c in Channel},
        }

    # Event bus subscriber ------------------------------------------------------------------
    async def deliver(self, event: EventEnvelope) -> int:
        delivered = 0
        for connection in list(self._connections.values()):
            if event.channel in connection.channels and self._enqueue(connection, event):
                delivered += 1
        return delivered

    def _enqueue(self, connection: ClientConnection, event: EventEnvelope) -> bool:
        if connection.closing:
            return False
        try:
            connection.queue.put_nowait(event)
            connection.consecutive_drops = 0
            return True
        except asyncio.QueueFull:
            self.metrics.count_ws_dropped()
            connection.consecutive_drops += 1
            if connection.consecutive_drops == 1:
                logger.warning("websocket send queue full; event dropped",
                               extra={"connection_id": connection.id, "event_type": event.type})
            if connection.consecutive_drops >= self.realtime.ws_max_slow_drops:
                asyncio.get_running_loop().create_task(
                    self._close(connection, CLOSE_TRY_AGAIN_LATER, "slow consumer"))
            return False

    # Lifecycle -----------------------------------------------------------------------------
    def _resolve_authenticator(self, websocket: WebSocket) -> TokenAuthenticator | None:
        if self.authenticator is not None:
            return self.authenticator
        container = getattr(getattr(websocket, "app", None), "state", None)
        container = getattr(container, "container", None)
        return getattr(container, "authenticator", None)

    async def serve(self, websocket: WebSocket, initial_channels: set[Channel]) -> None:
        origin = websocket.headers.get("origin")
        if not origin_allowed(origin, self.settings.cors_origins, websocket.headers.get("host")):
            logger.warning("websocket origin rejected", extra={"origin": origin})
            await websocket.close(code=CLOSE_POLICY_VIOLATION, reason="origin not allowed")
            return

        await websocket.accept()
        client_ip = websocket.client.host if websocket.client else "unknown"
        limit_error = self._limit_error(client_ip)
        if limit_error is not None:
            await self._send_now_raw(websocket, control_event(EventType.ERROR, limit_error))
            await websocket.close(code=CLOSE_TRY_AGAIN_LATER, reason="connection limit reached")
            return

        public = {c for c in initial_channels if permissions.is_public(c)}
        connection = ClientConnection(
            websocket=websocket, queue=asyncio.Queue(maxsize=self.settings.ws_send_queue_size),
            client_ip=client_ip, channels=public, pending_channels=set(initial_channels) - public,
        )
        self._connections[connection.id] = connection
        logger.info("websocket connected", extra={"connection_id": connection.id,
                                                  "active": self.active_count})
        close_code: int | None = CLOSE_NORMAL
        receiver: asyncio.Task[int | None] | None = None
        try:
            self._enqueue(connection, control_event(EventType.CONNECTION_ACK, {
                "connection_id": connection.id,
                "principal": {"role": connection.principal.role.value, "authenticated": False},
                "subscribed": sorted(c.value for c in connection.channels),
                "pending_auth": sorted(c.value for c in connection.pending_channels),
                "available_channels": [c.value for c in Channel],
                "channel_permissions": permissions.permission_table(),
                "auth": {"message": {"type": "auth", "token": "<bearer token>"},
                         "first_message_only": True,
                         "deadline_s": self.realtime.ws_auth_timeout_s,
                         "session_max_age_s": self.realtime.ws_session_max_age_s},
                "heartbeat_interval_s": self.settings.ws_heartbeat_interval_s,
                "idle_timeout_s": self.realtime.ws_idle_timeout_s,
                "max_message_bytes": self.settings.ws_max_message_bytes,
                "notice": "Public channels need no authentication. Simulation frames are "
                          "simulated (counterfactual) states, not observations.",
            }))
            connection.tasks.append(asyncio.create_task(self._sender(connection)))
            connection.tasks.append(asyncio.create_task(self._heartbeat(connection)))
            connection.tasks.append(asyncio.create_task(self._auth_deadline(connection)))
            receiver = asyncio.create_task(self._receive_loop(connection))
            stopper = asyncio.create_task(connection.stopped.wait())
            done, _ = await asyncio.wait({receiver, stopper}, return_when=asyncio.FIRST_COMPLETED)
            stopper.cancel()
            if receiver in done:
                close_code = receiver.result()
            else:
                close_code = None  # closed by _close (code already sent)
        except WebSocketDisconnect:
            close_code = None
        finally:
            if receiver is not None and not receiver.done():
                receiver.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await receiver
            await self._teardown(connection, close_code)

    def _limit_error(self, client_ip: str) -> dict[str, Any] | None:
        if self._closing or self.active_count >= self.settings.ws_max_connections:
            return {"code": "TOO_MANY_CONNECTIONS",
                    "message": "The server's WebSocket connection limit is reached; retry later.",
                    "max_connections": self.settings.ws_max_connections}
        anonymous_from_ip = sum(1 for c in self._connections.values()
                                if c.client_ip == client_ip and not c.principal.is_authenticated)
        if anonymous_from_ip >= self.realtime.ws_max_anonymous_per_ip:
            return {"code": "TOO_MANY_CONNECTIONS",
                    "message": "Too many anonymous connections from this address; retry later.",
                    "max_anonymous_per_ip": self.realtime.ws_max_anonymous_per_ip}
        return None

    async def _receive_loop(self, connection: ClientConnection) -> int | None:
        websocket = connection.websocket
        limit = self.settings.ws_max_message_bytes
        budget = self.realtime.ws_max_messages_per_minute
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return None
            if message.get("bytes") is not None:
                return CLOSE_UNSUPPORTED_DATA
            text = message.get("text") or ""
            if len(text.encode("utf-8")) > limit:
                logger.warning("websocket message too large", extra={
                    "connection_id": connection.id, "max_message_bytes": limit})
                return CLOSE_MESSAGE_TOO_BIG
            now = time.monotonic()
            connection.last_seen = now
            connection.messages_received += 1
            times = connection.message_times
            times.append(now)
            while times and now - times[0] > 60.0:
                times.popleft()
            if len(times) > budget:
                await self._send_error_now(connection, "RATE_LIMITED",
                                           "Too many messages; the connection is closed.",
                                           {"max_messages_per_minute": budget})
                return CLOSE_POLICY_VIOLATION
            code = await self._handle_message(connection, text)
            if code is not None:
                return code

    async def _handle_message(self, connection: ClientConnection, text: str) -> int | None:
        first = connection.messages_received == 1
        try:
            message = parse_client_message(text)
        except ProtocolError as exc:
            self._error(connection, exc.code, exc.message, exc.details)
            return None
        if isinstance(message, PingMessage):
            self._enqueue(connection, control_event(EventType.PONG))
            return None
        if isinstance(message, AuthMessage):
            return await self._authenticate(connection, message, first)
        assert isinstance(message, SubscribeMessage)
        channels = set(message.channels)
        if message.type == "unsubscribe":
            connection.channels -= channels
            connection.pending_channels -= channels
        else:
            denied = sorted((c for c in channels if not permissions.can_read(connection.principal, c)),
                            key=lambda c: c.value)
            if denied:
                anonymous = not connection.principal.is_authenticated
                self._error(
                    connection, "UNAUTHORIZED" if anonymous else "FORBIDDEN",
                    "Authenticate first (send an auth message right after connecting)."
                    if anonymous else "The token's role may not read these channel(s).",
                    {"channels": {c.value: permissions.required_roles(c) for c in denied}})
            connection.channels |= channels - set(denied)
        self._enqueue(connection, control_event(EventType.SUBSCRIPTION_ACK, {
            "action": message.type, "subscribed": sorted(c.value for c in connection.channels)}))
        return None

    async def _authenticate(self, connection: ClientConnection, message: AuthMessage,
                            first: bool) -> int | None:
        reauth = connection.principal.is_authenticated
        in_window = time.monotonic() - connection.connected_at <= self.realtime.ws_auth_timeout_s
        if not reauth and not (first and in_window):
            self.auth_failures += 1
            await self._send_error_now(
                connection, "AUTH_WINDOW_CLOSED",
                "The auth message must be the first message, sent within "
                f"{self.realtime.ws_auth_timeout_s:g} s of connecting; reconnect to authenticate.")
            return CLOSE_POLICY_VIOLATION
        authenticator = self._resolve_authenticator(connection.websocket)
        if authenticator is None:
            principal, code = None, "AUTH_NOT_CONFIGURED"
        else:
            principal, code = authenticate_token(authenticator, message.token)
        if principal is None:
            self.auth_failures += 1
            logger.warning("websocket authentication failed",
                           extra={"connection_id": connection.id, "code": code,
                                  "client_ip": connection.client_ip})
            text = ("Authentication is not configured on this server."
                    if code == "AUTH_NOT_CONFIGURED" else "Invalid token.")
            await self._send_error_now(connection, code, text)
            return CLOSE_UNAUTHORIZED
        if reauth and principal.name != connection.principal.name:
            # Switching identity on a live connection would keep channels granted to the
            # previous principal; require a new connection instead.
            await self._send_error_now(connection, "IDENTITY_CHANGE",
                                       "Re-authentication must use the same identity.")
            return CLOSE_POLICY_VIOLATION
        if not reauth:
            same = sum(1 for c in self._connections.values()
                       if c.principal.name == principal.name and c is not connection)
            if same >= self.realtime.ws_max_per_principal:
                await self._send_error_now(
                    connection, "TOO_MANY_CONNECTIONS",
                    "Too many concurrent connections for this token.",
                    {"max_per_principal": self.realtime.ws_max_per_principal})
                return CLOSE_TRY_AGAIN_LATER
        connection.principal = principal
        connection.authenticated_at = time.monotonic()
        granted = {c for c in connection.pending_channels if permissions.can_read(principal, c)}
        denied = connection.pending_channels - granted
        connection.pending_channels = set()
        connection.channels |= granted
        logger.info("websocket authenticated", extra={
            "connection_id": connection.id, "principal": principal.name,
            "role": principal.role.value, "reauth": reauth})
        if denied:
            await self._send_error_now(
                connection, "FORBIDDEN", "The token's role may not read this channel.",
                {"channels": {c.value: permissions.required_roles(c) for c in denied}})
            return CLOSE_FORBIDDEN
        self._enqueue(connection, control_event(EventType.AUTH_ACK, {
            "principal": {"name": principal.name, "role": principal.role.value,
                          "authenticated": True},
            "session_expires_in_s": self.realtime.ws_session_max_age_s,
            "subscribed": sorted(c.value for c in connection.channels),
            "readable_channels": sorted(c.value for c in Channel
                                        if permissions.can_read(principal, c)),
        }))
        return None

    def _error(self, connection: ClientConnection, code: str, message: str,
               details: dict[str, Any] | None = None) -> None:
        self._enqueue(connection, control_event(
            EventType.ERROR, {"code": code, "message": message, "details": details or {}}))

    async def _send_error_now(self, connection: ClientConnection, code: str, message: str,
                              details: dict[str, Any] | None = None) -> None:
        """Send an error before closing (bypasses the queue, after anything already queued)."""
        await self._flush(connection)
        with contextlib.suppress(Exception):
            await self._send_now(connection, control_event(
                EventType.ERROR, {"code": code, "message": message, "details": details or {}}))

    async def _flush(self, connection: ClientConnection) -> None:
        while not connection.queue.empty():
            item = connection.queue.get_nowait()
            with contextlib.suppress(Exception):
                await self._send_now(connection, item)

    async def _sender(self, connection: ClientConnection) -> None:
        while True:
            item = await connection.queue.get()
            await self._send_now(connection, item)
            self.metrics.count_ws_sent()

    async def _heartbeat(self, connection: ClientConnection) -> None:
        interval = self.settings.ws_heartbeat_interval_s
        idle = self.realtime.ws_idle_timeout_s
        max_age = self.realtime.ws_session_max_age_s
        tick = min(interval, idle / 2 if idle else interval, max_age / 2, 1.0)
        next_beat = time.monotonic() + interval
        while True:
            await asyncio.sleep(tick)
            now = time.monotonic()
            if idle and now - connection.last_seen > idle:
                await self._send_error_now(connection, "IDLE_TIMEOUT",
                                           f"No client message for {idle:g} s.")
                await self._close(connection, CLOSE_TIMEOUT, "idle timeout")
                return
            if (connection.authenticated_at is not None
                    and now - connection.authenticated_at > max_age):
                await self._send_error_now(connection, "SESSION_EXPIRED",
                                           "The authenticated session expired; reconnect.")
                await self._close(connection, CLOSE_UNAUTHORIZED, "session expired")
                return
            if now >= next_beat:
                next_beat = now + interval
                self._enqueue(connection, control_event(EventType.HEARTBEAT, {
                    "reply_with": {"type": "ping"}}))

    async def _auth_deadline(self, connection: ClientConnection) -> None:
        await asyncio.sleep(self.realtime.ws_auth_timeout_s)
        if connection.pending_channels and not connection.principal.is_authenticated:
            await self._send_error_now(connection, "AUTH_TIMEOUT",
                                       "This channel requires authentication; none was "
                                       "received in time.",
                                       {"channels": sorted(c.value for c in
                                                           connection.pending_channels)})
            await self._close(connection, CLOSE_TIMEOUT, "authentication timeout")

    async def _send_now(self, connection: ClientConnection, event: EventEnvelope) -> None:
        async with connection.send_lock:
            await connection.websocket.send_text(event.model_dump_json())

    @staticmethod
    async def _send_now_raw(websocket: WebSocket, event: EventEnvelope) -> None:
        await websocket.send_text(event.model_dump_json())

    async def _close(self, connection: ClientConnection, code: int, reason: str) -> bool:
        """Close from the server side (any task). Idempotent; returns True if a frame was sent."""
        if connection.closing:
            return False
        connection.closing = True
        connection.close_code = code
        sent = False
        if connection.websocket.application_state == WebSocketState.CONNECTED:
            with contextlib.suppress(Exception):
                await connection.websocket.close(code=code, reason=reason)
                sent = True
        connection.stopped.set()
        return sent

    async def _teardown(self, connection: ClientConnection, close_code: int | None) -> None:
        self._connections.pop(connection.id, None)
        current = asyncio.current_task()
        for task in connection.tasks:
            if task is not current:
                task.cancel()
        for task in connection.tasks:
            if task is not current:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        if close_code is not None:
            await self._close(connection, close_code, "")
        logger.info("websocket disconnected", extra={
            "connection_id": connection.id,
            "close_code": connection.close_code if connection.close_code is not None
            else close_code,
            "active": self.active_count})

    async def close_all(self, code: int = CLOSE_GOING_AWAY) -> int:
        """Close every connection (used at shutdown). Returns the number closed."""
        self._closing = True
        closed = 0
        for connection in list(self._connections.values()):
            self._connections.pop(connection.id, None)
            for task in connection.tasks:
                task.cancel()
            if await self._close(connection, code, "server shutting down"):
                closed += 1
        logger.info("websocket connections closed", extra={"closed": closed, "close_code": code})
        return closed

    def reopen(self) -> None:
        self._closing = False
