"""Application configuration (pydantic-settings).

Every setting can be supplied as an environment variable with the ``TRANSITIQ_`` prefix
(for example ``TRANSITIQ_ENVIRONMENT=production``) or through ``backend/.env``.
Complex values (lists, token lists) are JSON encoded. See ``backend/.env.example``.
"""

from __future__ import annotations

import re
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app import __version__

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent

_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_PRINCIPAL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class Role(StrEnum):
    """Authorization roles. ``admin`` implicitly satisfies every role requirement."""

    PUBLIC = "public"
    TRAFFIC_OPERATOR = "traffic_operator"
    EMERGENCY_OPERATOR = "emergency_operator"
    ADMIN = "admin"


class TokenConfig(BaseModel):
    """One API token. Only the SHA-256 hex digest of the token is configured, never the token."""

    name: str = Field(description="Principal name used in audit logs (not a person's identity).")
    role: Role
    sha256: str = Field(description="Lower-case hex SHA-256 digest of the bearer token.")

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not _PRINCIPAL_NAME.match(value):
            raise ValueError("token name must match [A-Za-z0-9_.-]{1,64}")
        return value

    @field_validator("sha256")
    @classmethod
    def _check_digest(cls, value: str) -> str:
        value = value.strip().lower()
        if not _SHA256_HEX.match(value):
            raise ValueError("sha256 must be a 64-character hex digest of the token")
        return value

    @field_validator("role")
    @classmethod
    def _no_public_tokens(cls, value: Role) -> Role:
        if value is Role.PUBLIC:
            raise ValueError("public access needs no token; configure an operator or admin role")
        return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TRANSITIQ_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "TransitIQ API"
    app_version: str = __version__
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    api_prefix: str = "/api/v1"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    docs_enabled: bool | None = Field(
        default=None, description="None = enabled outside production, disabled in production."
    )

    # Database (SQLite is the approved store; the URL is configurable)
    database_url: str = "sqlite:///./var/transitiq.db"
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=5, ge=0, le=100)
    db_pool_timeout_s: float = Field(default=10.0, gt=0)
    db_pool_recycle_s: int = Field(default=1800, ge=-1)
    db_echo: bool = False
    db_auto_migrate: bool = Field(
        default=False, description="Run Alembic upgrade head at startup (development convenience)."
    )

    # HTTP / CORS
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    cors_allow_credentials: bool = False
    max_request_body_bytes: int = Field(default=1_048_576, ge=1)
    request_timeout_s: float | None = Field(default=30.0, gt=0)
    hsts_enabled: bool = False
    serve_frontend: bool = Field(
        default=True, description="Serve the built web application (frontend/dist) at / when it exists."
    )
    frontend_dist: Path | None = Field(default=None, description="Override the frontend build folder.")

    # Authentication
    auth_tokens: list[TokenConfig] = Field(default_factory=list)

    # Rate limiting (in-memory, single process)
    rate_limit_enabled: bool = True
    rate_limit_requests: int = Field(default=120, ge=1)
    rate_limit_window_s: float = Field(default=60.0, gt=0)
    rate_limit_max_clients: int = Field(default=10_000, ge=1)
    trust_forwarded_for: bool = Field(
        default=False, description="Use the first X-Forwarded-For hop as the client key."
    )

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    # WebSocket
    ws_enabled: bool = True
    ws_max_connections: int = Field(default=100, ge=1)
    ws_heartbeat_interval_s: float = Field(default=15.0, gt=0)
    ws_max_message_bytes: int = Field(default=4096, ge=64)
    ws_send_queue_size: int = Field(default=100, ge=1)

    # Future dataset integration (only checked for existence; never loaded in Phase 2A)
    project_root: Path = PROJECT_ROOT
    dataset_registry_path: Path = Path("datasets/dataset_registry.json")
    require_dataset_registry: bool = False

    # Phase 2B data services
    data_services_enabled: bool = Field(
        default=True, description="Load the dataset context and register the Phase 2B services."
    )
    dataset_version: str | None = Field(
        default=None, description="None = the registry's recommended_application_dataset."
    )
    replay_start: str | None = Field(
        default="2026-09-28T08:00:00+06:00",
        description="Start of the replay clock (a timestamp of the SYNTHETIC history).",
    )
    replay_speed: float = Field(default=1.0, ge=0, le=3600)
    dataset_cache_days: int = Field(default=4, ge=1, le=30)
    ws_broadcast_enabled: bool = True  # push traffic/alerts/network_health on each replay interval
    ws_broadcast_poll_s: float = Field(default=2.0, gt=0, le=60)
    dataset_verify_checksums: bool = Field(
        default=True, description="Verify SHA-256 of committed dataset files at startup."
    )

    # Feature flags
    feature_test_events: bool = Field(
        default=True, description="Enable the admin-only infrastructure test-event endpoint."
    )
    feature_metrics_endpoint: bool = True

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                import json

                return json.loads(text)
            return [item.strip() for item in text.split(",") if item.strip()]
        return value

    @field_validator("cors_origins")
    @classmethod
    def _normalize_origins(cls, value: list[str]) -> list[str]:
        return [origin.rstrip("/") for origin in value]

    @field_validator("api_prefix")
    @classmethod
    def _check_prefix(cls, value: str) -> str:
        if not re.fullmatch(r"(/[a-z0-9_-]+)+", value):
            raise ValueError("api_prefix must look like /api/v1")
        return value

    @model_validator(mode="after")
    def _validate_consistency(self) -> "Settings":
        if "*" in self.cors_origins and self.cors_allow_credentials:
            raise ValueError("wildcard CORS origins cannot be combined with credentials")
        digests = [token.sha256 for token in self.auth_tokens]
        if len(digests) != len(set(digests)):
            raise ValueError("auth_tokens contains duplicate token digests")
        names = [token.name for token in self.auth_tokens]
        if len(names) != len(set(names)):
            raise ValueError("auth_tokens contains duplicate token names")
        if self.environment is Environment.PRODUCTION:
            problems: list[str] = []
            if self.debug:
                problems.append("debug must be false")
            if "*" in self.cors_origins:
                problems.append("wildcard CORS origins are not allowed")
            if not any(token.role is Role.ADMIN for token in self.auth_tokens):
                problems.append("at least one admin token digest must be configured")
            if self.database_url.startswith("sqlite") and ":memory:" in self.database_url:
                problems.append("an in-memory database cannot be used")
            if problems:
                raise ValueError("invalid production configuration: " + "; ".join(problems))
        return self

    # Derived values -----------------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def docs_active(self) -> bool:
        if self.docs_enabled is None:
            return not self.is_production
        return self.docs_enabled

    @property
    def resolved_dataset_registry_path(self) -> Path:
        path = self.dataset_registry_path
        return path if path.is_absolute() else (self.project_root / path)

    def safe_summary(self) -> dict[str, object]:
        """Settings summary for startup diagnostics: contains no secrets."""
        from sqlalchemy.engine import make_url

        return {
            "app_name": self.app_name,
            "app_version": self.app_version,
            "environment": self.environment.value,
            "debug": self.debug,
            "api_prefix": self.api_prefix,
            "docs_enabled": self.docs_active,
            "database_url": make_url(self.database_url).render_as_string(hide_password=True),
            "db_auto_migrate": self.db_auto_migrate,
            "cors_origins": self.cors_origins,
            "auth_principals_configured": len(self.auth_tokens),
            "auth_roles_configured": sorted({token.role.value for token in self.auth_tokens}),
            "rate_limit": f"{self.rate_limit_requests}/{self.rate_limit_window_s:g}s"
            if self.rate_limit_enabled
            else "disabled",
            "max_request_body_bytes": self.max_request_body_bytes,
            "request_timeout_s": self.request_timeout_s,
            "ws_enabled": self.ws_enabled,
            "ws_max_connections": self.ws_max_connections,
            "dataset_registry_path": str(self.resolved_dataset_registry_path),
            "log_level": self.log_level,
            "log_format": self.log_format,
        }


@lru_cache
def get_settings() -> Settings:
    """Settings loaded from the environment / ``backend/.env`` (cached)."""
    return Settings()
