"""Backend-owned infrastructure tables.

Phase 2A defines **no dataset tables**. The only table is the admin audit log that
``docs/architecture.md`` §11 plans for admin actions; it does not depend on any dataset.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutils import now_dhaka
from app.db.base import AwareDateTime, Base


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(AwareDateTime(), default=now_dhaka, index=True)
    actor: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}")


class IncidentRecord(Base):
    """Operator-entered incidents and road closures (Phase 2B, migration 0002).

    Times are stored as UTC and returned in Asia/Dhaka (``AwareDateTime``). ``status`` is
    derived from the times and ``cleared_at`` (see ``app/services/incidents.py``).
    """

    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    road_id: Mapped[str] = mapped_column(String(48), index=True)
    sim_edge_index: Mapped[int] = mapped_column(Integer)
    incident_type: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16))
    capacity_multiplier: Mapped[float] = mapped_column(Float)
    speed_multiplier: Mapped[float] = mapped_column(Float)
    closed: Mapped[bool] = mapped_column(Boolean)
    starts_at: Mapped[datetime] = mapped_column(AwareDateTime(), index=True)
    ends_at: Mapped[datetime] = mapped_column(AwareDateTime(), index=True)
    template_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    description: Mapped[str | None] = mapped_column(String(280), nullable=True)
    created_at: Mapped[datetime] = mapped_column(AwareDateTime(), default=now_dhaka)
    created_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    cleared_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True, index=True)
    cleared_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
