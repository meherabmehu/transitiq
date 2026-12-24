"""Engine, session factory, transaction helper and database health checks.

SQLAlchemy 2.x **synchronous** engine (ADR-002): SQLite has no useful async driver story
for this workload and FastAPI runs sync dependencies/endpoints in its thread pool.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import BACKEND_DIR, Settings

logger = logging.getLogger("transitiq.db")


def _is_memory_sqlite(url: str) -> bool:
    parsed = make_url(url)
    return parsed.get_backend_name() == "sqlite" and parsed.database in (None, "", ":memory:")


def _ensure_sqlite_directory(url: str) -> None:
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite" or _is_memory_sqlite(url):
        return
    path = Path(parsed.database)
    if not path.is_absolute():
        path = Path.cwd() / path
    path.parent.mkdir(parents=True, exist_ok=True)


def build_engine(settings: Settings) -> Engine:
    url = settings.database_url
    parsed = make_url(url)
    kwargs: dict[str, Any] = {"echo": settings.db_echo, "pool_pre_ping": True}
    if parsed.get_backend_name() == "sqlite":
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": settings.db_pool_timeout_s}
        if _is_memory_sqlite(url):
            # One shared connection, otherwise every connection sees a different empty database.
            kwargs["poolclass"] = StaticPool
            kwargs.pop("pool_pre_ping")
        else:
            _ensure_sqlite_directory(url)
            kwargs.update(
                pool_size=settings.db_pool_size,
                max_overflow=settings.db_max_overflow,
                pool_timeout=settings.db_pool_timeout_s,
                pool_recycle=settings.db_pool_recycle_s,
            )
    else:
        kwargs.update(
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout_s,
            pool_recycle=settings.db_pool_recycle_s,
        )
    engine = create_engine(url, **kwargs)
    if parsed.get_backend_name() == "sqlite":
        event.listen(engine, "connect", _sqlite_pragmas)
    return engine


def _sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


class Database:
    def __init__(self, settings: Settings, engine: Engine | None = None) -> None:
        self.settings = settings
        self.engine = engine or build_engine(settings)
        self.session_factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False, class_=Session
        )

    @property
    def backend_name(self) -> str:
        return self.engine.url.get_backend_name()

    def session(self) -> Session:
        return self.session_factory()

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Open a session, commit on success, roll back and re-raise on any exception."""
        session = self.session_factory()
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    def check_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1")).scalar_one()
        except Exception as exc:  # report the failure class only, never the URL or credentials
            logger.warning("database health check failed", extra={"error_type": type(exc).__name__})
            return {"status": "error", "backend": self.backend_name, "error": type(exc).__name__}
        return {
            "status": "ok",
            "backend": self.backend_name,
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    def check_spatial(self) -> dict[str, Any]:
        """PostGIS check only when a PostgreSQL URL is configured; SQLite is not applicable."""
        if self.backend_name != "postgresql":
            return {
                "status": "not_applicable",
                "backend": self.backend_name,
                "reason": "spatial extension checks apply only to PostgreSQL/PostGIS",
            }
        try:
            with self.engine.connect() as connection:
                version = connection.execute(text("SELECT postgis_version()")).scalar_one()
        except Exception as exc:
            return {"status": "error", "backend": self.backend_name, "error": type(exc).__name__}
        return {"status": "ok", "backend": self.backend_name, "postgis_version": str(version)}

    def migration_status(self) -> dict[str, Any]:
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory

        try:
            script = ScriptDirectory.from_config(alembic_config(self.settings.database_url))
            heads = set(script.get_heads())
            with self.engine.connect() as connection:
                current = set(MigrationContext.configure(connection).get_current_heads())
        except Exception as exc:
            return {"status": "error", "error": type(exc).__name__}
        if not current:
            status = "not_initialized"
        elif current == heads:
            status = "up_to_date"
        else:
            status = "pending"
        return {"status": status, "current": sorted(current), "head": sorted(heads)}

    def upgrade_to_head(self) -> None:
        from alembic import command

        cfg = alembic_config(self.settings.database_url)
        with self.engine.begin() as connection:
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "head")

    def dispose(self) -> None:
        self.engine.dispose()


def alembic_config(database_url: str) -> Any:
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    return cfg
