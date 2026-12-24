"""Bearer-token authentication and role-based authorization.

* Tokens are configured only as SHA-256 digests (``TRANSITIQ_AUTH_TOKENS``). There are no
  default tokens and no default admin account.
* A presented token is hashed and compared with every configured digest using
  ``hmac.compare_digest`` (no early exit on the first match).
* With no tokens configured, every protected endpoint fails closed (401 ``AUTH_NOT_CONFIGURED``).
* ``admin`` satisfies every role requirement.

Helper CLI (prints a new random token and its digest; store only the digest in config)::

    python -m app.core.security generate --name ops-1 --role traffic_operator
    python -m app.core.security hash        # reads a token from stdin, prints its digest
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Annotated, Callable

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import Role, TokenConfig
from app.core.errors import AppError

MAX_TOKEN_LENGTH = 512
_WWW_AUTH = {"WWW-Authenticate": 'Bearer realm="transitiq"'}

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Operator or admin bearer token. Read endpoints are public.",
)


@dataclass(frozen=True)
class Principal:
    name: str
    role: Role

    @property
    def is_authenticated(self) -> bool:
        return self.role is not Role.PUBLIC


ANONYMOUS = Principal(name="anonymous", role=Role.PUBLIC)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TokenAuthenticator:
    def __init__(self, tokens: list[TokenConfig]) -> None:
        self._tokens = [(t.sha256.encode("ascii"), Principal(t.name, t.role)) for t in tokens]

    @property
    def configured(self) -> bool:
        return bool(self._tokens)

    def authenticate(self, token: str) -> Principal | None:
        if not token or len(token) > MAX_TOKEN_LENGTH:
            return None
        presented = hash_token(token).encode("ascii")
        match: Principal | None = None
        for digest, principal in self._tokens:
            if hmac.compare_digest(presented, digest):
                match = principal
        return match


def role_satisfies(principal: Principal, roles: frozenset[Role] | set[Role]) -> bool:
    """True if ``principal`` holds one of ``roles``; ``admin`` satisfies every requirement.

    An empty ``roles`` set means public (anyone, including anonymous, is allowed).
    """
    if not roles:
        return True
    return principal.is_authenticated and (principal.role is Role.ADMIN or principal.role in roles)


def authenticate_token(authenticator: TokenAuthenticator, token: object) -> tuple[Principal | None, str]:
    """Non-HTTP authentication (WebSocket first message). Returns ``(principal, code)``.

    ``code`` is ``"OK"``, ``"AUTH_NOT_CONFIGURED"`` or ``"UNAUTHORIZED"``. The token itself is
    never logged or returned.
    """
    if not authenticator.configured:
        return None, "AUTH_NOT_CONFIGURED"
    if not isinstance(token, str):
        return None, "UNAUTHORIZED"
    principal = authenticator.authenticate(token)
    if principal is None:
        return None, "UNAUTHORIZED"
    return principal, "OK"


def _authenticator(request: Request) -> TokenAuthenticator:
    return request.app.state.container.authenticator


def get_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> Principal:
    """Resolve the caller. Missing credentials give the anonymous public principal."""
    if credentials is None:
        if request.headers.get("authorization"):
            raise AppError(401, "UNAUTHORIZED", "Malformed Authorization header; use Bearer.",
                           headers=_WWW_AUTH)
        return ANONYMOUS
    authenticator = _authenticator(request)
    if not authenticator.configured:
        raise AppError(
            401,
            "AUTH_NOT_CONFIGURED",
            "Authentication is not configured on this server; protected endpoints are disabled.",
            headers=_WWW_AUTH,
        )
    principal = authenticator.authenticate(credentials.credentials)
    if principal is None:
        raise AppError(401, "UNAUTHORIZED", "Invalid bearer token.", headers=_WWW_AUTH)
    request.state.principal = principal.name
    return principal


def require_roles(*roles: Role) -> Callable[..., Principal]:
    """Dependency factory: the caller must hold one of ``roles`` (admin always passes)."""
    allowed = frozenset(roles) | {Role.ADMIN}

    def dependency(
        request: Request, principal: Annotated[Principal, Depends(get_principal)]
    ) -> Principal:
        if not principal.is_authenticated:
            if not _authenticator(request).configured:
                raise AppError(
                    401,
                    "AUTH_NOT_CONFIGURED",
                    "Authentication is not configured on this server; "
                    "protected endpoints are disabled.",
                    headers=_WWW_AUTH,
                )
            raise AppError(401, "UNAUTHORIZED", "A bearer token is required.", headers=_WWW_AUTH)
        if principal.role not in allowed:
            raise AppError(
                403,
                "FORBIDDEN",
                "The token's role is not allowed to perform this action.",
                {"required_roles": sorted(r.value for r in allowed)},
            )
        return principal

    dependency.__name__ = "require_" + "_or_".join(sorted(r.value for r in allowed))
    return dependency


AdminPrincipal = Annotated[Principal, Depends(require_roles(Role.ADMIN))]
OperatorPrincipal = Annotated[
    Principal, Depends(require_roles(Role.TRAFFIC_OPERATOR, Role.EMERGENCY_OPERATOR))
]
TrafficOperatorPrincipal = Annotated[Principal, Depends(require_roles(Role.TRAFFIC_OPERATOR))]
EmergencyOperatorPrincipal = Annotated[Principal, Depends(require_roles(Role.EMERGENCY_OPERATOR))]


def _cli() -> None:  # pragma: no cover - manual helper
    import argparse
    import json
    import secrets
    import sys

    parser = argparse.ArgumentParser(description="TransitIQ token helper")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="create a random token and print its config entry")
    gen.add_argument("--name", required=True)
    gen.add_argument("--role", required=True, choices=[r.value for r in Role if r is not Role.PUBLIC])
    sub.add_parser("hash", help="read a token from stdin and print its SHA-256 digest")
    args = parser.parse_args()
    if args.command == "generate":
        token = secrets.token_urlsafe(32)
        entry = {"name": args.name, "role": args.role, "sha256": hash_token(token)}
        print("token (give to the client, do not store in config):", token)
        print("config entry for TRANSITIQ_AUTH_TOKENS:", json.dumps(entry))
    else:
        print(hash_token(sys.stdin.readline().strip()))


if __name__ == "__main__":  # pragma: no cover
    _cli()
