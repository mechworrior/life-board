"""What a plugin with its own rows needs to store writes from several devices safely
(docs/plugins/authoring.md, section 3)."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field
from sqlmodel import Session, SQLModel


def _to_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:  # year 1 or 9999 with an offset
        raise ValueError("date out of range") from None


# Input types that only accept what SQLite can store; use them for every such input.
UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
SqliteInt = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]


@contextmanager
def write_transaction(session: Session) -> Iterator[None]:
    """Hold SQLite's write lock from before the first read; commit at the end, roll back on error.

    The driver only opens a transaction at the first write, so without this another writer can
    commit between our read and our write and we would overwrite it from a stale row. The
    rollback expires everything the session has loaded, so reads in the block are fresh (and
    uncommitted changes made before it are dropped). Never await in the block: every other
    writer waits for it.
    """
    session.rollback()
    try:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield
        session.commit()
    except BaseException:
        session.rollback()
        raise


class RowBody(BaseModel):
    """Base of a row's PUT body, which holds all of the row's fields."""

    created_at: UtcDatetime
    updated_at: UtcDatetime  # last write wins


def put_row[Row: SQLModel](session: Session, model: type[Row], id: UUID, body: RowBody) -> Row:
    """The idempotent upsert behind a `PUT /<rows>/{id}`, for a table whose columns are `id`,
    `received_at` and the fields of `body`. Returns the row as it now is: the stored one when
    `body` is not newer. An edit never moves `created_at`. Call it inside write_transaction.
    """
    row = session.get(model, str(id))
    if row is None:
        row = model(id=str(id), **body.model_dump())
    elif body.updated_at <= row.updated_at:
        return row
    else:
        row.sqlmodel_update(body.model_dump(exclude={"created_at"}))
    row.received_at = datetime.now(UTC)
    session.add(row)
    session.flush()
    return row
