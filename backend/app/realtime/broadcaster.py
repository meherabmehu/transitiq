"""Replay broadcaster: pushes the public live streams whenever the replay clock reaches a new
5-minute interval.

Events (all public channels, all carrying ``synthetic: true`` and ``time_basis: "replay"``):

* ``traffic.updated`` on ``traffic``: interval, timestamp, network summary and compact
  per-road arrays in simulation-edge order (``road_ids`` is sent once per connection
  lifetime by ``GET /network``; here the arrays are aligned to ``GET /traffic`` order):
  ``speed_kph`` (null = missing), ``congestion_level`` (-1 unknown, 0 free … 3 heavy) and
  ``closed``.
* ``alerts.updated`` on ``alerts``: the active alert list (same objects as ``GET /alerts``)
  plus ``added`` / ``removed`` alert ids since the previous interval.
* ``network_health.updated`` on ``network_health``: observed/missing/stale counts, mean
  speed ratio, live incident count.

Delivery is best effort; REST stays the source of truth. A frozen clock (replay speed 0)
broadcasts once at startup.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.realtime.bus import EventBus
from app.core.timeutils import now_dhaka
from app.realtime.events import Channel, EventEnvelope

logger = logging.getLogger("transitiq.realtime.broadcaster")


def _num(x: float) -> float | None:
    return None if x is None or not math.isfinite(float(x)) else round(float(x), 2)


class ReplayBroadcaster:
    def __init__(self, runtime: Any, bus: EventBus, poll_s: float = 2.0) -> None:
        self.rt = runtime
        self.bus = bus
        self.poll_s = poll_s
        self.last_interval: int | None = None
        self._alert_ids: set[str] = set()
        self.published = 0
        self.errors = 0
        self._task: asyncio.Task | None = None

    # -- payloads (run in a worker thread) ---------------------------------------------------
    def _base(self, interval: int, snap: Any) -> dict[str, Any]:
        return {"interval": interval, "timestamp": snap.timestamp.isoformat(), "time_basis": "replay",
                "synthetic": True, "dataset_version": self.rt.ctx.version}

    def build_traffic(self, interval: int) -> list[EventEnvelope]:
        """traffic.updated and network_health.updated (fast: one cached state snapshot)."""
        snap = self.rt.state.snapshot(interval)
        base = self._base(interval, snap)
        summary = snap.summary()
        return [
            EventEnvelope(type="traffic.updated", channel=Channel.TRAFFIC, payload={
                **base, "summary": summary,
                "speed_kph": [_num(v) for v in snap.speed_obs.tolist()],
                "congestion_level": [int(v) for v in snap.congestion_level.tolist()],
                "closed": [bool(v) for v in snap.closed.tolist()],
            }),
            EventEnvelope(type="network_health.updated", channel=Channel.NETWORK_HEALTH, payload={
                **base, **{k: summary.get(k) for k in ("edges", "observed", "missing", "stale")},
                "closed_edges": int(snap.closed.sum()), "live_incidents": len(snap.live_incidents or {}),
            }),
        ]

    def build_alerts(self, interval: int) -> list[EventEnvelope]:
        """alerts.updated (slower: advances the alert state and its forecasts)."""
        alerts_svc = self.rt.services.get("alerts")
        if alerts_svc is None or not hasattr(alerts_svc, "alerts_at"):
            return []
        try:
            alerts = [a.model_dump(mode="json") for a in alerts_svc.alerts_at(interval)]
        except Exception as exc:  # noqa: BLE001 - alerts are optional
            logger.debug("alerts not broadcast", extra={"reason": str(exc)})
            return []
        ids = {a["alert_id"] for a in alerts}
        ev = EventEnvelope(type="alerts.updated", channel=Channel.ALERTS, payload={
            **self._base(interval, self.rt.state.snapshot(interval)), "alerts": alerts, "count": len(alerts),
            "added": sorted(ids - self._alert_ids), "removed": sorted(self._alert_ids - ids)})
        self._alert_ids = ids
        return [ev]

    def build(self, interval: int) -> list[EventEnvelope]:
        return self.build_traffic(interval) + self.build_alerts(interval)

    # -- loop --------------------------------------------------------------------------------
    async def _publish(self, events: list[EventEnvelope]) -> None:
        for ev in events:
            ev.emitted_at = now_dhaka()  # stamped when sent, so delivery delay excludes build time
            await self.bus.publish(ev)
            self.published += 1

    async def tick(self) -> bool:
        interval = self.rt.ctx.clock.current_interval()
        if interval == self.last_interval:
            return False
        self.last_interval = interval
        await self._publish(await run_in_threadpool(self.build_traffic, interval))
        if self.rt.ctx.clock.current_interval() == interval:  # skip stale alert work if the clock moved on
            await self._publish(await run_in_threadpool(self.build_alerts, interval))
        return True

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep broadcasting
                self.errors += 1
                logger.exception("replay broadcast failed")
            await asyncio.sleep(self.poll_s)

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self.run(), name="replay-broadcaster")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
