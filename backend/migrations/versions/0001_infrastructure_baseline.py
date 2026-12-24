"""infrastructure baseline: admin audit log (no dataset tables)

Revision ID: 0001
Revises:
Create Date: 2026-12-24

Backend-owned, dataset-independent and fully reversible (downgrade drops the table).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_audit_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=False), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=128), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_audit_log")),
    )
    with op.batch_alter_table("admin_audit_log") as batch:
        batch.create_index(batch.f("ix_admin_audit_log_occurred_at"), ["occurred_at"])
        batch.create_index(batch.f("ix_admin_audit_log_action"), ["action"])


def downgrade() -> None:
    with op.batch_alter_table("admin_audit_log") as batch:
        batch.drop_index(batch.f("ix_admin_audit_log_action"))
        batch.drop_index(batch.f("ix_admin_audit_log_occurred_at"))
    op.drop_table("admin_audit_log")
