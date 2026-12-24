"""Timestamp conventions.

All API timestamps are timezone-aware ISO-8601 strings in Asia/Dhaka (UTC+06:00).

Asia/Dhaka is represented as a fixed UTC+06:00 offset instead of an IANA zone lookup:
Bangladesh has observed UTC+06:00 without daylight saving time since 2009-12-31, and
Windows Python has no system tz database (``zoneinfo`` would need the extra ``tzdata``
package). See ``backend/docs/architecture_decisions.md`` (ADR-008).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from pydantic import AwareDatetime, PlainSerializer

DHAKA_TZ = timezone(timedelta(hours=6), "Asia/Dhaka")

#: Freshness threshold from docs/api_specification.md: ``stale`` is true if data_age_s > 600.
STALE_AFTER_S = 600


def now_dhaka() -> datetime:
    """Current wall-clock time as an aware datetime in Asia/Dhaka."""
    return datetime.now(DHAKA_TZ)


def to_dhaka(value: datetime) -> datetime:
    """Convert an aware datetime to Asia/Dhaka. Naive datetimes are rejected."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetimes are not allowed; include a UTC offset")
    return value.astimezone(DHAKA_TZ)


def isoformat_dhaka(value: datetime) -> str:
    return to_dhaka(value).isoformat()


def compute_freshness(
    as_of: datetime, now: datetime | None = None, stale_after_s: int = STALE_AFTER_S
) -> dict[str, object]:
    """Return the standard ``as_of`` / ``data_age_s`` / ``stale`` freshness fields."""
    current = now or now_dhaka()
    age = max(0, int((to_dhaka(current) - to_dhaka(as_of)).total_seconds()))
    return {"as_of": to_dhaka(as_of), "data_age_s": age, "stale": age > stale_after_s}


#: Pydantic type for API fields: input must carry an offset; output is serialized in Asia/Dhaka.
DhakaDatetime = Annotated[
    AwareDatetime,
    PlainSerializer(isoformat_dhaka, return_type=str, when_used="json"),
]
