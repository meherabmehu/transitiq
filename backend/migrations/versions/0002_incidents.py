"""incidents: operator-entered incidents and road closures

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-24

Backend-owned table (no dataset rows are copied). Fully reversible.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "incidents",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("road_id", sa.String(length=48), nullable=False),
        sa.Column("sim_edge_index", sa.Integer(), nullable=False),
        sa.Column("incident_type", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("capacity_multiplier", sa.Float(), nullable=False),
        sa.Column("speed_multiplier", sa.Float(), nullable=False),
        sa.Column("closed", sa.Boolean(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=False), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=False), nullable=False),
        sa.Column("template_id", sa.String(length=16), nullable=True),
        sa.Column("description", sa.String(length=280), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("cleared_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("cleared_by", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incidents")),
    )
    with op.batch_alter_table("incidents") as batch:
        batch.create_index(batch.f("ix_incidents_road_id"), ["road_id"])
        batch.create_index(batch.f("ix_incidents_starts_at"), ["starts_at"])
        batch.create_index(batch.f("ix_incidents_ends_at"), ["ends_at"])
        batch.create_index(batch.f("ix_incidents_cleared_at"), ["cleared_at"])


def downgrade() -> None:
    with op.batch_alter_table("incidents") as batch:
        batch.drop_index(batch.f("ix_incidents_cleared_at"))
        batch.drop_index(batch.f("ix_incidents_ends_at"))
        batch.drop_index(batch.f("ix_incidents_starts_at"))
        batch.drop_index(batch.f("ix_incidents_road_id"))
    op.drop_table("incidents")
