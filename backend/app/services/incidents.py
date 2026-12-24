"""Incident and road-closure service (F08, C5) backed by the SQLite ``incidents`` table.

* Incidents are operator inputs on **wall-clock** Asia/Dhaka time (``start="now"`` or an
  aware timestamp). Status is derived: ``scheduled`` (start in the future), ``active``,
  ``cleared`` (``clear_reason`` = ``operator`` or ``expired`` once the end time passed).
* ``road_id`` must be one of the 517 simulation edges (``ctx.sim_index``); unknown roads
  give 404 ``UNKNOWN_ROAD``.
* Templates: ``template_id`` (INC001-INC150) fills type, road, severity, capacity and
  speed multipliers and duration from ``datasets/scenarios/incident_library.parquet``.
  Network-wide templates (``affected_edge_id == "ALL"``, heavy rain) are refused: an
  incident belongs to one road.
* Every create / update / clear writes an audit row (``admin_audit_log``) and publishes a
  WebSocket event on ``incidents`` (operator channel) and, when the effect on a road
  changes, a ``closure.updated`` event on ``closures`` (public; no actor names).
* ``active_effects(at_interval)`` gives the per-road effect for the routing, traffic-state
  and simulation services. Several incidents on one road combine as the **minimum**
  capacity and speed multiplier (the rule of the V2.1 traffic generator), closed if any
  incident closes the road.

``at_interval`` is an interval of the replay timeline (``ctx.clock``); it is mapped to
wall-clock time as ``now + (at_interval - ctx.clock.current_interval()) * 5 min`` so the
current replay interval means "now" and later intervals look ahead. Without a clock the
argument is ignored and "now" is used.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import and_, func, or_, select

from app.core.errors import AppError
from app.core.security import Principal
from app.core.timeutils import now_dhaka, to_dhaka
from app.db.models import AdminAuditLog, IncidentRecord
from app.domains.base import ServiceStatus
from app.domains.operations import (
    INCIDENTS_INFO,
    Incident,
    IncidentCreate,
    IncidentSeverity,
    IncidentType,
    IncidentUpdate,
)
from app.realtime.events import Channel, EventEnvelope
from app.realtime.publish import Publisher

logger = logging.getLogger("transitiq.incidents")

INTERVAL_MINUTES = 5
EFFECTS_CACHE_MAX = 256  # (version, minute) entries; each is a small dict of affected roads
LIBRARY_RELATIVE = "incident_library.parquet"

#: Defaults when neither the request nor a template gives them (config ``incidents.*``
#: speed multipliers of the V2.1 generator are not exposed per type; 1.0 = no speed effect).
DEFAULT_SEVERITY = {
    IncidentType.MINOR_ACCIDENT: IncidentSeverity.MEDIUM,
    IncidentType.MAJOR_ACCIDENT: IncidentSeverity.HIGH,
    IncidentType.VEHICLE_BREAKDOWN: IncidentSeverity.LOW,
    IncidentType.SIGNAL_FAILURE: IncidentSeverity.MEDIUM,
    IncidentType.COMPLETE_ROAD_CLOSURE: IncidentSeverity.CLOSURE,
    IncidentType.ROAD_CLOSURE: IncidentSeverity.CLOSURE,
    IncidentType.WATERLOGGING: IncidentSeverity.HIGH,
    IncidentType.ROAD_CONSTRUCTION: IncidentSeverity.MEDIUM,
    IncidentType.ROAD_WORKS: IncidentSeverity.MEDIUM,
    IncidentType.PUBLIC_GATHERING: IncidentSeverity.MEDIUM,
}


def _actor(actor: str | Principal) -> tuple[str, str]:
    if isinstance(actor, Principal):
        return actor.name, actor.role.value
    return str(actor), "unspecified"


class IncidentServiceImpl:
    info = INCIDENTS_INFO
    implementation = "sqlite-incident-store"

    def __init__(self, ctx: Any, database: Any, event_bus: Any = None,
                 library_path: Path | None = None) -> None:
        self.ctx = ctx
        self.database = database
        self.publisher = Publisher(event_bus)
        self._sim_index: dict[str, int] = dict(ctx.sim_index)
        self._library_path = library_path or Path(ctx.scenarios_dir) / LIBRARY_RELATIVE
        self._library: dict[str, dict[str, Any]] | None = None
        self._lock = threading.Lock()
        # (store version, minute) -> effects. Several entries, because one request asks for the
        # current interval and the forecast-horizon intervals; a single slot thrashed between them.
        self._effects_cache: OrderedDict[tuple, dict[str, dict]] = OrderedDict()
        self._version = 0

    # ---- status --------------------------------------------------------------------------
    def status(self) -> ServiceStatus:
        try:
            self.database.check_connection()
        except Exception:  # noqa: BLE001
            return ServiceStatus.ERROR
        return ServiceStatus.AVAILABLE if self._library_path.is_file() else ServiceStatus.DEGRADED

    # ---- templates -----------------------------------------------------------------------
    def templates(self) -> dict[str, dict[str, Any]]:
        if self._library is None:
            if not self._library_path.is_file():
                raise AppError(503, "DATASET_UNAVAILABLE", "The incident library is missing.",
                               {"dataset": "incident_library"})
            import pandas as pd

            df = pd.read_parquet(self._library_path, columns=[
                "incident_id", "incident_type", "affected_edge_id", "duration_minutes",
                "severity", "capacity_multiplier", "speed_multiplier", "closure_status"])
            self._library = {r["incident_id"]: r for r in df.to_dict("records")}
        return self._library

    # ---- helpers -------------------------------------------------------------------------
    def _road_index(self, road_id: str) -> int:
        try:
            return self._sim_index[road_id]
        except KeyError:
            raise AppError(404, "UNKNOWN_ROAD", "The road is not part of the simulation "
                           "network.", {"road_id": road_id}) from None

    @staticmethod
    def _status(row: IncidentRecord, now: datetime) -> tuple[str, str | None]:
        if row.cleared_at is not None and row.cleared_at <= now:
            return "cleared", "operator"
        if now >= row.ends_at:
            return "cleared", "expired"
        if now < row.starts_at:
            return "scheduled", None
        return "active", None

    def _to_model(self, row: IncidentRecord, now: datetime | None = None) -> Incident:
        now = now or now_dhaka()
        status, reason = self._status(row, now)
        return Incident(
            incident_id=row.id, road_id=row.road_id, sim_edge_index=row.sim_edge_index,
            type=IncidentType(row.incident_type), severity=IncidentSeverity(row.severity),
            capacity_multiplier=row.capacity_multiplier, speed_multiplier=row.speed_multiplier,
            closed=row.closed, start=row.starts_at, end=row.ends_at,
            duration_min=int(round((row.ends_at - row.starts_at).total_seconds() / 60)),
            status=status, clear_reason=reason, template_id=row.template_id,
            description=row.description, created_by=row.created_by, created_at=row.created_at,
            cleared_at=row.cleared_at,
        )

    def _audit(self, session: Any, actor: str | Principal, action: str, target: str,
               details: dict[str, Any]) -> None:
        name, role = _actor(actor)
        session.add(AdminAuditLog(actor=name, role=role, action=action, target=target,
                                  request_id=None, details_json=json.dumps(details, default=str)))

    def _publish(self, kind: str, incident: Incident, effect_changed: bool = True) -> None:
        self.publisher.publish(EventEnvelope(
            type=f"incident.{kind}", channel=Channel.INCIDENTS,
            payload=incident.model_dump(mode="json")))
        if effect_changed:
            self.publisher.publish(EventEnvelope(
                type="closure.updated", channel=Channel.CLOSURES,
                payload={"incident_id": incident.incident_id, "road_id": incident.road_id,
                         "status": incident.status, "closed": incident.closed,
                         "capacity_multiplier": incident.capacity_multiplier,
                         "start": incident.start.isoformat(),
                         "end": incident.end.isoformat() if incident.end else None,
                         "effect": self.active_effects().get(incident.road_id)}))

    def _invalidate(self) -> None:
        with self._lock:
            self._version += 1
            self._effects_cache.clear()

    # ---- queries -------------------------------------------------------------------------
    def list_incidents(self, limit: int, offset: int,
                       status: str | None) -> tuple[list[Incident], int]:
        now = now_dhaka()
        cond = None
        if status == "active":
            cond = and_(IncidentRecord.cleared_at.is_(None), IncidentRecord.starts_at <= now,
                        IncidentRecord.ends_at > now)
        elif status == "scheduled":
            cond = and_(IncidentRecord.cleared_at.is_(None), IncidentRecord.starts_at > now)
        elif status == "cleared":
            cond = or_(IncidentRecord.cleared_at.is_not(None), IncidentRecord.ends_at <= now)
        elif status is not None:
            raise AppError(422, "VALIDATION_ERROR", "status must be scheduled, active or cleared.")
        with self.database.transaction() as session:
            query = select(IncidentRecord)
            count = select(func.count()).select_from(IncidentRecord)
            if cond is not None:
                query, count = query.where(cond), count.where(cond)
            total = int(session.scalar(count) or 0)
            rows = session.scalars(query.order_by(IncidentRecord.starts_at.desc(),
                                                  IncidentRecord.id)
                                   .limit(limit).offset(offset)).all()
            return [self._to_model(r, now) for r in rows], total

    def get(self, incident_id: str) -> Incident:
        with self.database.transaction() as session:
            row = session.get(IncidentRecord, incident_id)
            if row is None:
                raise AppError(404, "NOT_FOUND", "Unknown incident.", {"incident_id": incident_id})
            return self._to_model(row)

    # ---- commands ------------------------------------------------------------------------
    def create(self, request: IncidentCreate, actor: str | Principal) -> Incident:
        template: dict[str, Any] = {}
        if request.template_id:
            template = self.templates().get(request.template_id) or {}
            if not template:
                raise AppError(404, "NOT_FOUND", "Unknown incident template.",
                               {"template_id": request.template_id})
            if template["affected_edge_id"] == "ALL":
                raise AppError(422, "VALIDATION_ERROR", "Network-wide templates (weather) "
                               "cannot be created as a road incident.",
                               {"template_id": request.template_id})
        road_id = request.road_id or template.get("affected_edge_id")
        itype = request.type or (IncidentType(template["incident_type"]) if template else None)
        cap = request.capacity_multiplier
        if cap is None and template:
            cap = float(template["capacity_multiplier"])
        duration = request.duration_min or (int(template["duration_minutes"]) if template else None)
        missing = [n for n, v in (("road_id", road_id), ("type", itype),
                                  ("capacity_multiplier", cap), ("duration_min", duration))
                   if v is None]
        if missing:
            raise AppError(422, "VALIDATION_ERROR", "Give a template_id or every required "
                           "field.", {"missing": missing})
        assert road_id is not None and itype is not None and cap is not None and duration
        index = self._road_index(road_id)
        speed = request.speed_multiplier
        if speed is None:
            speed = float(template["speed_multiplier"]) if template else 1.0
        closed = cap == 0.0 or itype in (IncidentType.COMPLETE_ROAD_CLOSURE,
                                         IncidentType.ROAD_CLOSURE)
        if closed:
            cap = 0.0
        severity = request.severity or (IncidentSeverity(template["severity"]) if template
                                        else DEFAULT_SEVERITY.get(itype, IncidentSeverity.MEDIUM))
        now = now_dhaka()
        start = now if request.start == "now" else to_dhaka(request.start)  # type: ignore[arg-type]
        if start < now - timedelta(hours=24):
            raise AppError(422, "VALIDATION_ERROR", "start may be at most 24 h in the past.")
        row = IncidentRecord(
            id="inc_" + uuid.uuid4().hex[:16], road_id=road_id, sim_edge_index=index,
            incident_type=itype.value, severity=severity.value, capacity_multiplier=float(cap),
            speed_multiplier=float(speed), closed=closed, starts_at=start,
            ends_at=start + timedelta(minutes=int(duration)), template_id=request.template_id,
            description=request.description, created_at=now, created_by=_actor(actor)[0])
        with self.database.transaction() as session:
            session.add(row)
            self._audit(session, actor, "incident.create", row.id,
                        {"road_id": road_id, "type": itype.value, "capacity_multiplier": cap,
                         "closed": closed, "start": start.isoformat(), "duration_min": duration,
                         "template_id": request.template_id})
            session.flush()
            incident = self._to_model(row, now)
        self._invalidate()
        logger.info("incident created", extra={"incident_id": incident.incident_id,
                                               "road_id": road_id, "status": incident.status})
        self._publish("created", incident)
        return incident

    def update(self, incident_id: str, request: IncidentUpdate,
               actor: str | Principal) -> Incident:
        changes = request.model_dump(exclude_none=True)
        if not changes:
            raise AppError(422, "VALIDATION_ERROR", "No fields to update.")
        now = now_dhaka()
        with self.database.transaction() as session:
            row = session.get(IncidentRecord, incident_id)
            if row is None:
                raise AppError(404, "NOT_FOUND", "Unknown incident.", {"incident_id": incident_id})
            if self._status(row, now)[0] == "cleared":
                raise AppError(409, "CONFLICT", "A cleared incident cannot be changed.",
                               {"incident_id": incident_id})
            if "capacity_multiplier" in changes:
                row.capacity_multiplier = float(changes["capacity_multiplier"])
                row.closed = row.capacity_multiplier == 0.0
            if "speed_multiplier" in changes:
                row.speed_multiplier = float(changes["speed_multiplier"])
            if "severity" in changes:
                row.severity = IncidentSeverity(changes["severity"]).value
            if "duration_min" in changes:
                row.ends_at = row.starts_at + timedelta(minutes=int(changes["duration_min"]))
            if "description" in changes:
                row.description = changes["description"]
            row.updated_at = now
            self._audit(session, actor, "incident.update", incident_id, changes)
            session.flush()
            incident = self._to_model(row, now)
        self._invalidate()
        self._publish("updated", incident)
        return incident

    def clear(self, incident_id: str, actor: str | Principal) -> None:
        now = now_dhaka()
        with self.database.transaction() as session:
            row = session.get(IncidentRecord, incident_id)
            if row is None:
                raise AppError(404, "NOT_FOUND", "Unknown incident.", {"incident_id": incident_id})
            if row.cleared_at is not None:
                raise AppError(409, "CONFLICT", "The incident is already cleared.",
                               {"incident_id": incident_id})
            row.cleared_at = now
            row.cleared_by = _actor(actor)[0]
            self._audit(session, actor, "incident.clear", incident_id, {"road_id": row.road_id})
            session.flush()
            incident = self._to_model(row, now)
        self._invalidate()
        logger.info("incident cleared", extra={"incident_id": incident_id})
        self._publish("cleared", incident)

    # ---- effects for routing / state / simulation -----------------------------------------
    def _time_for_interval(self, at_interval: int | None) -> datetime:
        now = now_dhaka()
        clock = getattr(self.ctx, "clock", None)
        if at_interval is None or clock is None:
            return now
        current = int(clock.current_interval())
        n = int(getattr(clock, "n_intervals", 0) or 0)
        delta = int(at_interval) - current
        if n:
            delta = (delta + n // 2) % n - n // 2  # shortest signed distance on the loop
        return now + timedelta(minutes=INTERVAL_MINUTES * delta)

    def effects_at(self, when: datetime) -> dict[str, dict]:
        """Per-road effect of the incidents active at ``when`` (aware datetime)."""
        when = to_dhaka(when)
        with self.database.transaction() as session:
            rows = session.scalars(select(IncidentRecord).where(
                IncidentRecord.starts_at <= when, IncidentRecord.ends_at > when,
                or_(IncidentRecord.cleared_at.is_(None), IncidentRecord.cleared_at > when),
            ).order_by(IncidentRecord.id)).all()
            out: dict[str, dict] = {}
            for r in rows:
                e = out.setdefault(r.road_id, {"closed": False, "capacity_multiplier": 1.0,
                                               "speed_multiplier": 1.0, "incident_ids": [],
                                               "sim_edge_index": r.sim_edge_index})
                e["closed"] = e["closed"] or r.closed
                e["capacity_multiplier"] = 0.0 if e["closed"] else min(
                    e["capacity_multiplier"], r.capacity_multiplier)
                e["speed_multiplier"] = min(e["speed_multiplier"], r.speed_multiplier)
                e["incident_ids"].append(r.id)
            return out

    def active_effects(self, at_interval: int | None = None) -> dict[str, dict]:
        """road_id -> {closed, capacity_multiplier, speed_multiplier, incident_ids, sim_edge_index}.

        Cached per (minute, store version) because the traffic state calls it per request, for
        several intervals at once (now and the forecast horizons).
        """
        when = self._time_for_interval(at_interval)
        key = (self._version, when.replace(second=0, microsecond=0))
        with self._lock:
            cached = self._effects_cache.get(key)
            if cached is not None:
                self._effects_cache.move_to_end(key)
        if cached is not None:
            return cached
        effects = self.effects_at(when)
        with self._lock:
            if self._version == key[0]:
                self._effects_cache[key] = effects
                while len(self._effects_cache) > EFFECTS_CACHE_MAX:
                    self._effects_cache.popitem(last=False)
        return effects


def build_incident_service(ctx: Any, database: Any, event_bus: Any = None) -> IncidentServiceImpl:
    return IncidentServiceImpl(ctx, database, event_bus)


__all__ = ["IncidentServiceImpl", "build_incident_service"]
