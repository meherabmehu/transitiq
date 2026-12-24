"""Client -> server WebSocket message schema (validated with pydantic, unknown fields rejected).

Every message is a JSON object whose kind is given by ``type`` (``action`` is accepted as
an alias for backwards compatibility with the Phase 2A protocol)::

    {"type": "auth",        "token": "<bearer token>"}   # first message only (or re-auth)
    {"type": "subscribe",   "channels": ["traffic", "alerts"]}
    {"type": "unsubscribe", "channels": ["alerts"]}
    {"type": "ping"}

Validation errors never echo the offending input (a mistyped token must not be reflected
back or logged).
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.core.security import MAX_TOKEN_LENGTH
from app.realtime.events import Channel


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthMessage(_Message):
    type: Literal["auth"]
    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH, repr=False)


class SubscribeMessage(_Message):
    type: Literal["subscribe", "unsubscribe"]
    channels: list[Channel] = Field(min_length=1, max_length=len(Channel))


class PingMessage(_Message):
    type: Literal["ping"]


ClientMessage = Annotated[AuthMessage | SubscribeMessage | PingMessage,
                          Field(discriminator="type")]
_adapter: TypeAdapter[Any] = TypeAdapter(ClientMessage)

KNOWN_TYPES = ("auth", "subscribe", "unsubscribe", "ping")


class ProtocolError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def parse_client_message(text: str) -> AuthMessage | SubscribeMessage | PingMessage:
    """Parse and validate one text frame; raises :class:`ProtocolError`."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        raise ProtocolError("INVALID_MESSAGE", "Messages must be JSON objects.") from None
    if not isinstance(data, dict):
        raise ProtocolError("INVALID_MESSAGE", "Messages must be JSON objects.")
    if "type" not in data and "action" in data:
        data = dict(data)
        data["type"] = data.pop("action")
    kind = data.get("type")
    if kind not in KNOWN_TYPES:
        raise ProtocolError("UNKNOWN_ACTION", "Supported message types: " + ", ".join(KNOWN_TYPES)
                            + ".", {"type": kind if isinstance(kind, str) and len(kind) <= 32
                                    else None})
    if kind in ("subscribe", "unsubscribe"):
        raw = data.get("channels")
        if isinstance(raw, list) and raw and all(isinstance(c, str) for c in raw):
            unknown = sorted({c for c in raw if c not in Channel._value2member_map_})
            if unknown:
                raise ProtocolError("UNKNOWN_CHANNEL", "Unknown channel(s).",
                                    {"unknown": [u[:32] for u in unknown][:10],
                                     "available": [c.value for c in Channel]})
    try:
        return _adapter.validate_python(data)
    except ValidationError as exc:
        # Report only locations and error types: never the input values.
        errors = [{"loc": [str(p) for p in err["loc"]], "type": err["type"]}
                  for err in exc.errors(include_input=False, include_url=False)][:10]
        raise ProtocolError("INVALID_MESSAGE", f"Invalid '{kind}' message.",
                            {"errors": errors}) from None
