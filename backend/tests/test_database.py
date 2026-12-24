"""Engine, sessions, transactions, migrations and the audit log endpoint."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select

from app.core.config import Settings
from app.core.errors import AppError
from app.core.timeutils import DHAKA_TZ
from app.db.database import Database, alembic_config
from app.db.models import AdminAuditLog
from app.db.session import DbSession
from app.main import create_app
from tests.helpers import auth


def _row(action: str = "test.action") -> AdminAuditLog:
    return AdminAuditLog(actor="tester", role="admin", action=action, details_json="{}")


def test_migrations_upgrade_and_downgrade(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'migrate.db').as_posix()}"
    cfg = alembic_config(url)
    command.upgrade(cfg, "head")
    database = Database(Settings(_env_file=None, database_url=url))
    tables = set(inspect(database.engine).get_table_names())
    assert {"admin_audit_log", "alembic_version"} <= tables
    assert database.migration_status()["status"] == "up_to_date"
    command.downgrade(cfg, "base")
    assert "admin_audit_log" not in set(inspect(database.engine).get_table_names())
    assert database.migration_status()["status"] == "not_initialized"
    database.dispose()


def test_model_metadata_matches_migration(tmp_path: Path) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    from app.db.base import Base

    url = f"sqlite:///{(tmp_path / 'diff.db').as_posix()}"
    command.upgrade(alembic_config(url), "head")
    database = Database(Settings(_env_file=None, database_url=url))
    with database.engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    database.dispose()
    assert diff == []


def test_transaction_helper_commits_and_rolls_back(client: TestClient) -> None:
    database: Database = client.app.state.container.database
    with database.transaction() as session:
        session.add(_row("committed"))
    with pytest.raises(RuntimeError):
        with database.transaction() as session:
            session.add(_row("rolled_back"))
            session.flush()
            raise RuntimeError("abort")
    with database.session() as session:
        actions = set(session.scalars(select(AdminAuditLog.action)).all())
    assert actions == {"committed"}


def test_request_session_commits_on_success_and_rolls_back_on_error(
    make_settings: Callable[..., Settings]
) -> None:
    app = create_app(make_settings())

    @app.post("/api/v1/_test/write")
    def write(session: DbSession, fail: bool = False) -> dict:
        session.add(_row("fail" if fail else "ok"))
        session.flush()
        if fail:
            raise AppError(409, "CONFLICT", "forced failure after a write")
        return {"written": True}

    with TestClient(app) as client:
        assert client.post("/api/v1/_test/write").status_code == 200
        failed = client.post("/api/v1/_test/write?fail=true")
        assert failed.status_code == 409 and failed.json()["error"]["code"] == "CONFLICT"
        with app.state.container.database.session() as session:
            actions = session.scalars(select(AdminAuditLog.action)).all()
    assert actions == ["ok"]


def test_aware_datetimes_round_trip_in_dhaka_time(client: TestClient) -> None:
    database: Database = client.app.state.container.database
    utc_moment = datetime(2026, 9, 2, 2, 30, tzinfo=timezone.utc)
    with database.transaction() as session:
        row = _row()
        row.occurred_at = utc_moment
        session.add(row)
    with database.session() as session:
        stored = session.scalars(select(AdminAuditLog)).one().occurred_at
    assert stored == utc_moment
    assert stored.utcoffset() == timedelta(hours=6)
    assert stored.isoformat() == "2026-09-02T08:30:00+06:00"
    assert stored.tzinfo == DHAKA_TZ


def test_naive_datetimes_cannot_be_stored(client: TestClient) -> None:
    database: Database = client.app.state.container.database
    with pytest.raises(Exception, match="naive"):
        with database.transaction() as session:
            row = _row()
            row.occurred_at = datetime(2026, 1, 1, 12, 0)
            session.add(row)


def test_connection_health_check_and_spatial_status(client: TestClient) -> None:
    database: Database = client.app.state.container.database
    assert database.check_connection()["status"] == "ok"
    assert database.check_spatial()["status"] == "not_applicable"


def test_audit_log_endpoint_paginates(client: TestClient) -> None:
    database: Database = client.app.state.container.database
    with database.transaction() as session:
        session.add_all([_row(f"action.{i}") for i in range(3)])
    first = client.get("/api/v1/system/audit-log?limit=2", headers=auth("admin")).json()
    assert first["pagination"] == {"limit": 2, "offset": 0, "total": 3, "next_offset": 2}
    assert [item["action"] for item in first["items"]] == ["action.2", "action.1"]
    second = client.get("/api/v1/system/audit-log?limit=2&offset=2", headers=auth("admin")).json()
    assert second["pagination"]["next_offset"] is None
    assert second["items"][0]["occurred_at"].endswith("+06:00")


def test_memory_database_is_supported_for_tests(make_client: Callable[..., TestClient]) -> None:
    client = make_client(database_url="sqlite:///:memory:")
    assert client.get("/api/v1/health/ready").json()["checks"]["migrations"]["status"] == \
        "up_to_date"
    database: Database = client.app.state.container.database
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(AdminAuditLog)) == 0
