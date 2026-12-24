"""WebSocket security settings (Phase 2B), read from ``TRANSITIQ_WS_*`` environment variables.

Kept apart from ``app/core/config.py`` so the realtime workstream can add settings without
editing the shared configuration module. The existing core settings (``ws_enabled``,
``ws_max_connections``, ``ws_heartbeat_interval_s``, ``ws_max_message_bytes``,
``ws_send_queue_size``) stay in ``Settings``.

========================================  =======  ==============================================
Environment variable                      Default  Meaning
========================================  =======  ==============================================
``TRANSITIQ_WS_AUTH_TIMEOUT_S``           5        Window after connect in which the first
                                                   ``{"type":"auth"}`` message is accepted.
``TRANSITIQ_WS_SESSION_MAX_AGE_S``        3600     An authenticated session must re-authenticate
                                                   within this many seconds or it is closed 4401.
``TRANSITIQ_WS_IDLE_TIMEOUT_S``           120      Close (4408) a connection that sent nothing
                                                   for this long (0 disables).
``TRANSITIQ_WS_MAX_PER_PRINCIPAL``        5        Concurrent connections per authenticated token.
``TRANSITIQ_WS_MAX_ANONYMOUS_PER_IP``     20       Concurrent anonymous connections per client IP.
``TRANSITIQ_WS_MAX_MESSAGES_PER_MINUTE``  120      Inbound message budget per connection (close
                                                   1008 when exceeded).
``TRANSITIQ_WS_MAX_SLOW_DROPS``           200      Consecutive dropped events (full send queue)
                                                   before a slow consumer is closed (1013).
========================================  =======  ==============================================
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RealtimeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRANSITIQ_", extra="ignore", env_file=None)

    ws_auth_timeout_s: float = Field(default=5.0, gt=0, le=60)
    ws_session_max_age_s: float = Field(default=3600.0, gt=0)
    ws_idle_timeout_s: float = Field(default=120.0, ge=0)
    ws_max_per_principal: int = Field(default=5, ge=1)
    ws_max_anonymous_per_ip: int = Field(default=20, ge=1)
    ws_max_messages_per_minute: int = Field(default=120, ge=1)
    ws_max_slow_drops: int = Field(default=200, ge=1)
