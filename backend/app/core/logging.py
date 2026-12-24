"""Structured logging (stdlib only) with request correlation and secret redaction."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import datetime
from typing import Any

from app.core.timeutils import DHAKA_TZ

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "transitiq_request_id", default=None
)

REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(
    r"(authorization|token|password|passwd|secret|cookie|api[_-]?key|sha256|digest|credential)",
    re.IGNORECASE,
)
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
_KV_SECRET = re.compile(
    r"(?i)\b(token|password|secret|api[_-]?key)=([^\s&;,]+)"
)

# Attributes present on every LogRecord; everything else was passed through ``extra``.
_RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def redact_text(text: str) -> str:
    text = _BEARER.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
    return _KV_SECRET.sub(lambda m: f"{m.group(1)}={REDACTED}", text)


def redact(value: Any, depth: int = 0) -> Any:
    """Recursively redact values stored under sensitive keys and bearer tokens in strings."""
    if depth > 6:
        return value
    if isinstance(value, dict):
        return {
            key: (REDACTED if _SENSITIVE_KEY.search(str(key)) else redact(item, depth + 1))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item, depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class RequestContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = request_id_var.get()
        return True


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    return {k: v for k, v in vars(record).items() if k not in _RESERVED and k != "request_id"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, DHAKA_TZ).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "request_id": getattr(record, "request_id", None),
        }
        for key, value in redact(_extras(record)).items():
            entry.setdefault(key, value)
        if record.exc_info:
            entry["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(entry, default=str, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        stamp = datetime.fromtimestamp(record.created, DHAKA_TZ).isoformat(timespec="seconds")
        extras = redact(_extras(record))
        suffix = " ".join(f"{k}={v}" for k, v in extras.items())
        line = (
            f"{stamp} {record.levelname:<7} {record.name} "
            f"[{getattr(record, 'request_id', None) or '-'}] {redact_text(record.getMessage())}"
        )
        if suffix:
            line = f"{line} | {suffix}"
        if record.exc_info:
            line = f"{line}\n{redact_text(self.formatException(record.exc_info))}"
        return line


_HANDLER_MARK = "_transitiq_handler"


def configure_logging(level: str = "INFO", fmt: str = "json") -> logging.Logger:
    """Configure the ``transitiq`` logger tree. Idempotent; does not touch the root logger."""
    logger = logging.getLogger("transitiq")
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            logger.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    setattr(handler, _HANDLER_MARK, True)
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())
    handler.addFilter(RequestContextFilter())
    logger.addHandler(handler)
    return logger
