"""Thread-safe, fire-and-forget publishing to the in-process event bus.

Services run in three kinds of threads: the event loop (async code), AnyIO worker threads
(sync FastAPI endpoints) and plain worker threads (the simulation loop). ``Publisher``
delivers from all three without blocking the caller for long, and never raises: a failed
publication is counted and logged (real-time delivery is best effort; REST is the source
of truth).
"""

from __future__ import annotations

import asyncio
import logging
import threading

import anyio.from_thread

from app.realtime.bus import EventBus
from app.realtime.events import EventEnvelope

logger = logging.getLogger("transitiq.realtime.publish")


class Publisher:
    def __init__(self, bus: EventBus | None) -> None:
        self.bus = bus
        self.loop: asyncio.AbstractEventLoop | None = None
        self.published = 0
        self.dropped = 0
        self._lock = threading.Lock()
        try:
            self.loop = asyncio.get_running_loop()
        except RuntimeError:
            pass

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def capture_loop(self) -> None:
        """Remember the event loop when called from an AnyIO worker thread (sync endpoint)."""
        if self.loop is not None and not self.loop.is_closed():
            return
        try:
            self.loop = anyio.from_thread.run_sync(asyncio.get_running_loop)
        except Exception:  # noqa: BLE001 - not in a worker thread
            pass

    def publish(self, event: EventEnvelope) -> None:
        if self.bus is None:
            return
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:  # inside the event loop thread
                self.loop = loop
                loop.create_task(self.bus.publish(event))
            else:
                self.capture_loop()
                if self.loop is None or self.loop.is_closed() or not self.loop.is_running():
                    raise RuntimeError("no running event loop bound")
                asyncio.run_coroutine_threadsafe(self.bus.publish(event), self.loop)
            with self._lock:
                self.published += 1
        except Exception as exc:  # noqa: BLE001 - best effort
            with self._lock:
                self.dropped += 1
            logger.debug("event not published", extra={"event_type": event.type,
                                                        "reason": str(exc)})
