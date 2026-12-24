"""Timestamp, freshness and pagination conventions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel, ValidationError

from app.api.pagination import Page, PaginationParams
from app.core.timeutils import DHAKA_TZ, DhakaDatetime, compute_freshness, now_dhaka, to_dhaka
from app.domains.base import parse_road_ids


class _Stamped(BaseModel):
    at: DhakaDatetime


def test_now_is_aware_dhaka_time() -> None:
    now = now_dhaka()
    assert now.utcoffset() == timedelta(hours=6)


def test_timestamps_serialize_in_dhaka_offset() -> None:
    model = _Stamped(at=datetime(2026, 9, 2, 2, 35, tzinfo=timezone.utc))
    assert model.model_dump(mode="json")["at"] == "2026-09-02T08:35:00+06:00"


def test_naive_input_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _Stamped(at=datetime(2026, 9, 2, 8, 35))
    with pytest.raises(ValueError):
        to_dhaka(datetime(2026, 9, 2, 8, 35))


def test_freshness_fields() -> None:
    now = datetime(2026, 9, 2, 8, 35, tzinfo=DHAKA_TZ)
    fresh = compute_freshness(now - timedelta(seconds=12), now)
    assert fresh["data_age_s"] == 12 and fresh["stale"] is False
    stale = compute_freshness(now - timedelta(seconds=601), now)
    assert stale["stale"] is True
    assert compute_freshness(now - timedelta(seconds=600), now)["stale"] is False


def test_page_envelope() -> None:
    page = Page[int].build([1, 2], PaginationParams(limit=2, offset=0), total=5)
    assert page.model_dump()["pagination"] == {"limit": 2, "offset": 0, "total": 5,
                                               "next_offset": 2}
    last = Page[int].build([5], PaginationParams(limit=2, offset=4), total=5)
    assert last.pagination.next_offset is None
    with pytest.raises(ValidationError):
        PaginationParams(limit=101)


def test_road_id_parsing() -> None:
    assert parse_road_ids(None) is None
    assert parse_road_ids("4926544729_9993222692_0, 1_2_1") == ["4926544729_9993222692_0", "1_2_1"]
    from app.core.errors import AppError

    with pytest.raises(AppError):
        parse_road_ids("1_2")
    with pytest.raises(AppError):
        parse_road_ids(",".join(["1_2_0"] * 1001))
