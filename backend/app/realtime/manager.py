"""WebSocket connection manager.

Responsibilities: origin check (consistent with CORS), connection cap, channel
subscriptions, per-connection bounded send queue, heartbeat, inbound message size limit,
and graceful close (1001) on shutdown.

Client -> server messages (JSON text)::

    {"action": "subscribe",   "channels": ["traffic", "alerts"]}
    {"action": "unsubscribe", "channels": ["alerts"]}
    {"action": "ping"}

Close codes: 1000 normal, 1001 server shutdown, 1003 binary frames, 1008 policy
(origin rejected), 1009 message too big, 1013 connection limit reached.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from app.core.config import Settings
from app.core.metrics import MetricsRegistry
from app.realtime.events import Channel, EventEnvelope, EventType, control_event

logger = logging.getLogger("transitiq.realtime")

CLOSE_NORMAL = 1000
CLOSE_GOING_AWAY = 1001
CLOSE_UNSUPPORTED_DATA = 1003
CLOSE_POLICY_VIOLATION = 1008
CLOSE_MESSAGE_TOO_BIG = 1009
CLOSE_TRY_AGAIN_LATER = 1013


def origin_allowed(origin: str | None, allowed: list[str]) -> bool:
    """Browsers always send Origin; non-browser clients may omit it (allowed)."""
    if origin is None:
        return True
    if "*" in allowed:
        return True
    return origin.rstrip("/") in allowed


@dataclass(eq=False)
class ClientConnection:
    websocket: WebSocket
    queue: asyncio.Queue[Any]
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    channels: set[Channel] = field(default_factory=set)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)


class ConnectionManager:
    def __init__(self, settings: Settings, metrics: MetricsRegistry) -> None:
        self.settings = settings
        self.metrics = metrics
        self._connections: dict[str, ClientConnection] = {}
        self._closing = False

    @property
    def active_count(self) -> int:
        return len(self._connections)

    def subscriber_count(self, channel: Channel) -> int:
        return sum(1 for c in self._connections.values() if channel in c.channels)

    # Event bus subscriber ------------------------------------------------------------------
    async def deliver(self, event: EventEnvelope) -> int:
        delivered = 0
        for connection in list(self._connections.values()):
            if event.channel in connection.channels and self._enqueue(connection, event):
                delivered += 1
        return delivered

    def _enqueue(self, connection: ClientConnection, event: EventEnvelope) -> bool:
        try:
            connection.queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            self.metrics.count_ws_dropped()
            logger.warning("websocket send queue full; event dropped",
                           extra={"connection_id": connection.id, "event_type": event.type})
            return False

    # Lifecycle -----------------------------------------------------------------------------
    async def serve(self, websocket: WebSocket, initial_channels: set[Channel]) -> None:
        origin = websocket.headers.get("origin")
        if not origin_allowed(origin, self.settings.cors_origins):
            logger.warning("websocket origin rejected", extra={"origin": origin})
            await websocket.close(code=CLOSE_POLICY_VIOLATION, reason="origin not allowed")
            return

        await websocket.accept()
        if self._closing or self.active_count >= self.settings.ws_max_connections:
            await self._send_now(websocket, control_event(
                EventType.ERROR,
                {"code": "TOO_MANY_CONNECTIONS",
                 "message": "The server's WebSocket connection limit is reached; retry later.",
                 "max_connections": self.settings.ws_max_connections}))
            await websocket.close(code=CLOSE_TRY_AGAIN_LATER, reason="connection limit reached")
            return

        connection = ClientConnection(
            websocket=websocket, queue=asyncio.Queue(maxsize=self.settings.ws_send_queue_size),
            channels=set(initial_channels),
        )
        self._connections[connection.id] = connection
        logger.info("websocket connected", extra={"connection_id": connection.id,
                                                  "active": self.active_count})
        close_code = CLOSE_NORMAL
        try:
            self._enqueue(connection, control_event(EventType.CONNECTION_ACK, {
                "connection_id": connection.id,
                "subscribed": sorted(c.value for c in connection.channels),
                "available_channels": [c.value for c in Channel],
                "heartbeat_interval_s": self.settings.ws_heartbeat_interval_s,
                "max_message_bytes": self.settings.ws_max_message_bytes,
                "notice": "Phase 2A infrastructure: only test events are published; "
                          "no live traffic data is available.",
            }))
            connection.tasks.append(asyncio.create_task(self._sender(connection)))
            connection.tasks.append(asyncio.create_task(self._heartbeat(connection)))
            close_code = await self._receive_loop(connection)
        except WebSocketDisconnect:
            close_code = CLOSE_NORMAL
        finally:
            await self._teardown(connection, close_code)

    async def _receive_loop(self, connection: ClientConnection) -> int | None:
        websocket = connection.websocket
        limit = self.settings.ws_max_message_bytes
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
            self._handle_message(connection, text)

    def _handle_message(self, connection: ClientConnection, text: str) -> None:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            self._error(connection, "INVALID_MESSAGE", "Messages must be JSON objects.")
            return
        if not isinstance(data, dict):
            self._error(connection, "INVALID_MESSAGE", "Messages must be JSON objects.")
            return
        action = data.get("action")
        if action == "ping":
            self._enqueue(connection, control_event(EventType.PONG))
            return
        if action in ("subscribe", "unsubscribe"):
            raw = data.get("channels")
            if not isinstance(raw, list) or not raw or not all(isinstance(c, str) for c in raw):
                self._error(connection, "INVALID_MESSAGE", "'channels' must be a non-empty list.")
                return
            unknown = sorted({c for c in raw if c not in Channel._value2member_map_})
            if unknown:
                self._error(connection, "UNKNOWN_CHANNEL", "Unknown channel(s).",
                            {"unknown": unknown, "available": [c.value for c in Channel]})
                return
            channels = {Channel(c) for c in raw}
            if action == "subscribe":
                connection.channels |= channels
            else:
                connection.channels -= channels
            self._enqueue(connection, control_event(EventType.SUBSCRIPTION_ACK, {
                "action": action, "subscribed": sorted(c.value for c in connection.channels)}))
            return
        self._error(connection, "UNKNOWN_ACTION", "Supported actions: subscribe, unsubscribe, ping.",
                    {"action": action if isinstance(action, str) else None})

    def _error(self, connection: ClientConnection, code: str, message: str,
               details: dict[str, Any] | None = None) -> None:
        self._enqueue(connection, control_event(
            EventType.ERROR, {"code": code, "message": message, "details": details or {}}))

    async def _sender(self, connection: ClientConnection) -> None:
        websocket = connection.websocket
        while True:
            item = await connection.queue.get()
            await self._send_now(websocket, item)
            self.metrics.count_ws_sent()

    async def _heartbeat(self, connection: ClientConnection) -> None:
        interval = self.settings.ws_heartbeat_interval_s
        while True:
            await asyncio.sleep(interval)
            self._enqueue(connection, control_event(EventType.HEARTBEAT))

    @staticmethod
    async def _send_now(websocket: WebSocket, event: EventEnvelope) -> None:
        await websocket.send_text(event.model_dump_json())

    async def _teardown(self, connection: ClientConnection, close_code: int | None) -> None:
        self._connections.pop(connection.id, None)
        for task in connection.tasks:
            task.cancel()
        for task in connection.tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        websocket = connection.websocket
        if close_code is not None and websocket.application_state == WebSocketState.CONNECTED:
            with contextlib.suppress(Exception):
                await websocket.close(code=close_code)
        logger.info("websocket disconnected", extra={
            "connection_id": connection.id, "close_code": close_code, "active": self.active_count})

    async def close_all(self, code: int = CLOSE_GOING_AWAY) -> int:
        """Close every connection (used at shutdown). Returns the number closed."""
        self._closing = True
        closed = 0
        for connection in list(self._connections.values()):
            self._connections.pop(connection.id, None)
            for task in connection.tasks:
                task.cancel()
            if connection.websocket.application_state == WebSocketState.CONNECTED:
                with contextlib.suppress(Exception):
                    await connection.websocket.close(code=code, reason="server shutting down")
                    closed += 1
        return closed

    def reopen(self) -> None:
        self._closing = False
