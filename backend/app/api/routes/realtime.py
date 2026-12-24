"""WebSocket endpoints.

* ``/api/v1/ws``            multiplexed stream; subscribe to channels with messages
* ``/api/v1/ws/{channel}``  pre-subscribed to one channel (e.g. ``/api/v1/ws/traffic``)

Authentication is **never** taken from the URL (query strings are logged by proxies and
servers): protected channels require ``{"type": "auth", "token": "..."}`` as the first
message. Channel permissions: ``app/realtime/permissions.py``; protocol, limits and close
codes: ``app/realtime/manager.py``.
"""

from __future__ import annotations

from fastapi import APIRouter, WebSocket

from app.realtime.events import Channel

router = APIRouter(tags=["realtime"])


@router.websocket("/ws")
async def websocket_stream(websocket: WebSocket) -> None:
    await websocket.app.state.container.connections.serve(websocket, set())


@router.websocket("/ws/{channel}")
async def websocket_channel(websocket: WebSocket, channel: Channel) -> None:
    await websocket.app.state.container.connections.serve(websocket, {channel})
