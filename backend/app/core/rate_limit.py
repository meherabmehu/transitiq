"""In-memory sliding-window rate limiter.

**Single process only.** State lives in this process's memory: with several Uvicorn
workers or hosts every worker enforces its own limit. A shared store (for example Redis)
is the documented production path (backend/docs/architecture_decisions.md, ADR-004).
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_s: int
    reset_after_s: int


class SlidingWindowRateLimiter:
    def __init__(
        self,
        limit: int,
        window_s: float,
        max_clients: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window_s = window_s
        self.max_clients = max_clients
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def check(self, key: str) -> RateDecision:
        now = self._clock()
        cutoff = now - self.window_s
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                hits = deque()
                self._hits[key] = hits
                self._evict(cutoff)
            else:
                self._hits.move_to_end(key)
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                retry = max(1, int(hits[0] + self.window_s - now + 0.999))
                return RateDecision(False, self.limit, 0, retry, retry)
            hits.append(now)
            reset = max(1, int(hits[0] + self.window_s - now + 0.999))
            return RateDecision(True, self.limit, self.limit - len(hits), 0, reset)

    def _evict(self, cutoff: float) -> None:
        """Bound memory: drop idle clients first, then the least recently seen."""
        if len(self._hits) <= self.max_clients:
            return
        for stale_key in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
            del self._hits[stale_key]
        while len(self._hits) > self.max_clients:
            self._hits.popitem(last=False)

    @property
    def tracked_clients(self) -> int:
        return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
