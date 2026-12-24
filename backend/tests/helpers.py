"""Test helpers: per-run random tokens (never real credentials)."""

from __future__ import annotations

import secrets

from app.core.config import TokenConfig
from app.core.security import hash_token

TOKENS = {
    "admin": secrets.token_urlsafe(32),
    "traffic_operator": secrets.token_urlsafe(32),
    "emergency_operator": secrets.token_urlsafe(32),
}


def auth(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKENS[role]}"}


def token_configs() -> list[TokenConfig]:
    return [
        TokenConfig(name=f"test-{role}", role=role, sha256=hash_token(token))
        for role, token in TOKENS.items()
    ]
