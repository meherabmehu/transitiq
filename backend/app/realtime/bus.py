"""In-process asynchronous event bus.

Publishers call ``await bus.publish(event)`` from the event loop. Code running in a worker
thread must hop to the loop first (``anyio.from_thread.run``). The bus is single-process;
a broker (for example Redis pub/sub) is the documented multi-process path (ADR-006).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from app.realtime.events import Channel, EventEnvelope

logger = logging.getLogger("transitiq.realtime.bus")

Subscriber = Callable[[EventEnvelope], Awaitable[int]]


class EventBus:
    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []
        self.published = 0

    def subscribe(self, subscriber: Subscriber) -> Callable[[], None]:
        self._subscribers.append(subscriber)

        def unsubscribe() -> None:
            if subscriber in self._subscribers:
                self._subscribers.remove(subscriber)

        return unsubscribe

    async def publish(self, event: EventEnvelope) -> int:
        """Deliver to every subscriber; returns the number of client deliveries queued."""
        if event.channel is None or not isinstance(event.channel, Channel):
            raise ValueError("bus events must target a channel")
        self.published += 1
        delivered = 0
        for subscriber in list(self._subscribers):
            try:
                delivered += await subscriber(event)
            except Exception:
                logger.exception("event subscriber failed", extra={"channel": event.channel})
        return delivered
