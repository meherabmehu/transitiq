"""Per-request session dependency.

The session commits when the endpoint returns normally and rolls back if the endpoint
(or anything after the ``yield``) raises; the exception is re-raised so the standard
error handlers still produce the envelope.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db.database import Database


def get_database(request: Request) -> Database:
    return request.app.state.container.database


def get_db_session(database: Annotated[Database, Depends(get_database)]) -> Iterator[Session]:
    session = database.session()
    try:
        yield session
        if session.in_transaction():
            session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db_session)]
