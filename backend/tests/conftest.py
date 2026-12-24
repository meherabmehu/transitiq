"""Shared fixtures. Every test gets its own temporary SQLite file; no dataset is read."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import token_configs


@pytest.fixture(autouse=True)
def _isolate_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore any TRANSITIQ_* variables of the developer's shell."""
    import os

    for key in list(os.environ):
        if key.upper().startswith("TRANSITIQ_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def factory(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "_env_file": None,
            "environment": "test",
            "database_url": f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
            "db_auto_migrate": True,
            "log_level": "WARNING",
            "project_root": tmp_path,
            "dataset_registry_path": Path("datasets/dataset_registry.json"),
            "auth_tokens": token_configs(),
            "ws_heartbeat_interval_s": 60.0,
            # Hermetic: a local frontend build would add the SPA catch-all route, which answers
            # routes that tests register after create_app. test_frontend_mount.py covers it.
            "serve_frontend": False,
        }
        values.update(overrides)
        return Settings(**values)

    return factory


@pytest.fixture
def make_client(make_settings: Callable[..., Settings]) -> Iterator[Callable[..., TestClient]]:
    opened: list[TestClient] = []

    def factory(app: FastAPI | None = None, raise_server_exceptions: bool = True,
                **overrides: Any) -> TestClient:
        application = app or create_app(make_settings(**overrides))
        client = TestClient(application, raise_server_exceptions=raise_server_exceptions)
        client.__enter__()
        opened.append(client)
        return client

    yield factory
    for client in reversed(opened):
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()
