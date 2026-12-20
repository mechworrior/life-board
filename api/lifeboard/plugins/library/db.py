"""Write transactions for read-then-write updates, and the order other devices read them in."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, func, select

from lifeboard.plugins.library.models import LibraryItem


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


def next_received_at(session: Session) -> datetime:
    """received_at for an item written now: later than every other item's, even when the clock
    ticks slowly or steps back. GET /changes pages by it, and a device that has read up to one
    row would never see a row written later with the same or an earlier time. Call it inside
    write_transaction, so no other writer can take the same one."""
    now = datetime.now(UTC)
    last = session.exec(select(func.max(LibraryItem.received_at))).one()
    return now if last is None else max(now, last + timedelta(microseconds=1))
