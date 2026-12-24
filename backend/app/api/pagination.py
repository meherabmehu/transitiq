"""Pagination convention: ``limit`` / ``offset`` query parameters and a page envelope.

Request:  ``?limit=20&offset=0`` (limit 1-100, default 20; offset >= 0)
Response: ``{"items": [...], "pagination": {"limit", "offset", "total", "next_offset"}}``
``next_offset`` is null on the last page.
"""

from __future__ import annotations

from typing import Annotated, Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel, Field

T = TypeVar("T")

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


class PaginationParams(BaseModel):
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(0, ge=0, le=1_000_000)


PageParams = Annotated[PaginationParams, Query()]


class PageInfo(BaseModel):
    limit: int
    offset: int
    total: int
    next_offset: int | None


class Page(BaseModel, Generic[T]):
    items: list[T]
    pagination: PageInfo

    @classmethod
    def build(cls, items: list[T], params: PaginationParams, total: int) -> "Page[T]":
        next_offset = params.offset + len(items)
        return cls(
            items=items,
            pagination=PageInfo(
                limit=params.limit,
                offset=params.offset,
                total=total,
                next_offset=next_offset if next_offset < total else None,
            ),
        )
