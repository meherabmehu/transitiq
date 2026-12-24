from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Environment, Role, Settings, TokenConfig
from app.core.security import hash_token

DIGEST = hash_token("example-token-for-config-tests")


def _settings(**values: object) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_defaults_are_safe_for_development() -> None:
    settings = _settings()
    assert settings.environment is Environment.DEVELOPMENT
    assert settings.debug is False
    assert settings.api_prefix == "/api/v1"
    assert settings.auth_tokens == []  # no default tokens, no default admin
    assert settings.rate_limit_requests == 120
    assert settings.rate_limit_window_s == 60
    assert settings.docs_active is True
    assert "*" not in settings.cors_origins


def test_environment_variables_use_the_transitiq_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRANSITIQ_ENVIRONMENT", "test")
    monkeypatch.setenv("TRANSITIQ_CORS_ORIGINS", "http://a.example, http://b.example/")
    monkeypatch.setenv(
        "TRANSITIQ_AUTH_TOKENS", json.dumps([{"name": "ops", "role": "admin", "sha256": DIGEST}])
    )
    monkeypatch.setenv("TRANSITIQ_RATE_LIMIT_REQUESTS", "7")
    settings = _settings()
    assert settings.environment is Environment.TEST
    assert settings.cors_origins == ["http://a.example", "http://b.example"]
    assert settings.auth_tokens[0].role is Role.ADMIN
    assert settings.rate_limit_requests == 7


def test_cors_origins_accept_a_json_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRANSITIQ_CORS_ORIGINS", '["http://x.example"]')
    assert _settings().cors_origins == ["http://x.example"]


def _admin() -> list[TokenConfig]:
    return [TokenConfig(name="admin-1", role=Role.ADMIN, sha256=DIGEST)]


def test_valid_production_configuration_disables_docs_by_default() -> None:
    settings = _settings(environment="production", auth_tokens=_admin(),
                         cors_origins=["https://transitiq.example"])
    assert settings.is_production
    assert settings.docs_active is False
    explicit = _settings(environment="production", auth_tokens=_admin(), docs_enabled=True)
    assert explicit.docs_active is True


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"debug": True, "auth_tokens": "admin"}, "debug must be false"),
        ({"cors_origins": ["*"], "auth_tokens": "admin"}, "wildcard CORS"),
        ({}, "admin token digest"),
        ({"auth_tokens": "admin", "database_url": "sqlite:///:memory:"}, "in-memory database"),
    ],
)
def test_production_configuration_fails_fast(overrides: dict, message: str) -> None:
    values = dict(overrides)
    if values.get("auth_tokens") == "admin":
        values["auth_tokens"] = _admin()
    with pytest.raises(ValidationError) as excinfo:
        _settings(environment="production", **values)
    assert message in str(excinfo.value)


def test_operator_token_alone_is_not_enough_for_production() -> None:
    with pytest.raises(ValidationError, match="admin token digest"):
        _settings(environment="production",
                  auth_tokens=[TokenConfig(name="ops", role=Role.TRAFFIC_OPERATOR, sha256=DIGEST)])


def test_wildcard_origins_with_credentials_are_rejected_everywhere() -> None:
    with pytest.raises(ValidationError, match="credentials"):
        _settings(cors_origins=["*"], cors_allow_credentials=True)


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "x", "role": "admin", "sha256": "not-a-digest"},
        {"name": "x", "role": "public", "sha256": DIGEST},
        {"name": "bad name!", "role": "admin", "sha256": DIGEST},
        {"name": "x", "role": "superuser", "sha256": DIGEST},
    ],
)
def test_invalid_token_entries_are_rejected(entry: dict) -> None:
    with pytest.raises(ValidationError):
        TokenConfig(**entry)


def test_duplicate_token_digests_are_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate token digests"):
        _settings(auth_tokens=[TokenConfig(name="a", role=Role.ADMIN, sha256=DIGEST),
                               TokenConfig(name="b", role=Role.ADMIN, sha256=DIGEST)])


def test_invalid_api_prefix_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _settings(api_prefix="api/v1/")


def test_safe_summary_contains_no_secrets() -> None:
    settings = _settings(
        database_url="postgresql://user:supersecret@db.example/transitiq", auth_tokens=_admin()
    )
    text = json.dumps(settings.safe_summary(), default=str)
    assert "supersecret" not in text
    assert DIGEST not in text
    assert settings.safe_summary()["auth_principals_configured"] == 1


def test_relative_registry_path_resolves_against_project_root(tmp_path: Path) -> None:
    settings = _settings(project_root=tmp_path)
    assert settings.resolved_dataset_registry_path == tmp_path / "datasets" / "dataset_registry.json"
