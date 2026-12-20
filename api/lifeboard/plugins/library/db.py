"""Write transactions for read-then-write updates."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlmodel import Session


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
