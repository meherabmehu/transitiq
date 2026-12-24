"""In-process request metrics.

Only values measured from real requests handled by this process are reported. Metrics
for capabilities that do not exist yet are listed explicitly as ``not_available``.
Counters reset when the process restarts and are per worker.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

LATENCY_SAMPLES_PER_ROUTE = 1000

#: Metrics that need Phase 2B services. Reported as not available, never estimated.
FUTURE_METRICS: dict[str, str] = {
    "routing_latency_ms": "requires the Phase 2B routing service",
    "prediction_latency_ms": "requires the Phase 2B prediction service",
    "dataset_freshness_s": "requires the Phase 2B dataset loader and traffic state store",
    "simulation_step_duration_ms": "requires the Phase 2B simulation service",
    "alert_lead_time_s": "requires the Phase 2B alert service",
}


def percentile(sorted_values: list[float], q: float) -> float | None:
    """Nearest-rank percentile of an ascending list."""
    if not sorted_values:
        return None
    rank = max(1, math.ceil(q / 100.0 * len(sorted_values)))
    return sorted_values[rank - 1]


@dataclass
class _RouteStats:
    count: int = 0
    errors_4xx: int = 0
    errors_5xx: int = 0
    latencies_ms: deque[float] = field(
        default_factory=lambda: deque(maxlen=LATENCY_SAMPLES_PER_ROUTE)
    )


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._routes: dict[tuple[str, str], _RouteStats] = {}
        self._status_counts: dict[int, int] = {}
        self._in_flight = 0
        self._started = time.monotonic()
        self.rate_limited = 0
        self.ws_messages_sent = 0
        self.ws_events_dropped = 0

    def request_started(self) -> None:
        with self._lock:
            self._in_flight += 1

    def request_finished(self, method: str, route: str, status: int, duration_ms: float) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            stats = self._routes.setdefault((method, route), _RouteStats())
            stats.count += 1
            if 400 <= status < 500:
                stats.errors_4xx += 1
            elif status >= 500:
                stats.errors_5xx += 1
            stats.latencies_ms.append(duration_ms)
            self._status_counts[status] = self._status_counts.get(status, 0) + 1
            if status == 429:
                self.rate_limited += 1

    def count_ws_sent(self, n: int = 1) -> None:
        with self._lock:
            self.ws_messages_sent += n

    def count_ws_dropped(self, n: int = 1) -> None:
        with self._lock:
            self.ws_events_dropped += n

    @property
    def in_flight(self) -> int:
        return self._in_flight

    def snapshot(self, ws_connections: int | None = None) -> dict[str, Any]:
        with self._lock:
            routes = []
            total = errors_4xx = errors_5xx = 0
            for (method, route), stats in sorted(self._routes.items()):
                ordered = sorted(stats.latencies_ms)
                total += stats.count
                errors_4xx += stats.errors_4xx
                errors_5xx += stats.errors_5xx
                routes.append(
                    {
                        "method": method,
                        "route": route,
                        "count": stats.count,
                        "errors_4xx": stats.errors_4xx,
                        "errors_5xx": stats.errors_5xx,
                        "latency_ms": {
                            "samples": len(ordered),
                            "p50": _round(percentile(ordered, 50)),
                            "p95": _round(percentile(ordered, 95)),
                            "p99": _round(percentile(ordered, 99)),
                            "max": _round(ordered[-1] if ordered else None),
                        },
                    }
                )
            return {
                "uptime_s": round(time.monotonic() - self._started, 1),
                "requests": {
                    "total": total,
                    "errors_4xx": errors_4xx,
                    "errors_5xx": errors_5xx,
                    "rate_limited": self.rate_limited,
                    "in_flight": self._in_flight,
                    "by_status": {str(k): v for k, v in sorted(self._status_counts.items())},
                },
                "routes": routes,
                "websocket": {
                    "active_connections": ws_connections,
                    "messages_sent": self.ws_messages_sent,
                    "events_dropped": self.ws_events_dropped,
                },
                "not_available": {
                    name: {"status": "not_available", "reason": reason}
                    for name, reason in FUTURE_METRICS.items()
                },
                "scope": "single process; counters reset on restart; latency over the last "
                f"{LATENCY_SAMPLES_PER_ROUTE} requests per route",
            }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)
