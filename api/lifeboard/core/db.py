"""Database engine and session dependency."""

import sqlite3
import threading
import time
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine

from lifeboard.core.settings import get_settings

# Statements a summary connection may run: reads, and the transaction control the session uses.
_READ_ACTIONS = {
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
    sqlite3.SQLITE_TRANSACTION,
    sqlite3.SQLITE_SAVEPOINT,
}


def _read_only(action: int, arg1: str | None, arg2: str | None, *_: str | None) -> int:
    if action in _READ_ACTIONS:
        return sqlite3.SQLITE_OK
    # PRAGMA with no value only reads it (`PRAGMA query_only`, not `PRAGMA query_only=OFF`).
    if action == sqlite3.SQLITE_PRAGMA and arg2 is None:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


# Connections opened together (worker threads, Alembic) race to switch to WAL, and the loser
# fails at once with "database is locked" instead of waiting: serialise the switch here and
# retry briefly for another process.
_wal_lock = threading.Lock()
WAL_RETRY_S = 2.0


def ensure_wal(dbapi_connection: sqlite3.Connection) -> None:
    """Switch the file to WAL unless it already is (fresh from Alembic, or a restored copy).

    WAL: readers (summaries, possibly hung) never block writers. synchronous stays FULL.
    """
    cursor = dbapi_connection.cursor()
    try:
        if cursor.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
            return
        give_up = time.monotonic() + WAL_RETRY_S
        mode = None
        while True:
            try:
                with _wal_lock:
                    mode = cursor.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                if mode == "wal":
                    return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or time.monotonic() > give_up:
                    raise
            if time.monotonic() > give_up:
                raise sqlite3.OperationalError(f"could not switch to WAL (journal_mode={mode})")
            time.sleep(0.02)
    finally:
        cursor.close()


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(settings.database_url)
    event.listen(engine, "connect", lambda dbapi_connection, _: ensure_wal(dbapi_connection))
    return engine


@lru_cache
def get_summary_engine() -> Engine:
    """Read-only engine for plugin summaries: a write raises instead of taking the lock."""
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # NullPool: every summary gets a fresh connection, closed when its session ends.
    engine = create_engine(settings.database_url, poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _query_only(dbapi_connection, _record) -> None:
        ensure_wal(dbapi_connection)  # first: query_only would refuse the switch
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA query_only=ON")
        cursor.close()
        # query_only alone can be switched off again; the authorizer refuses that and any write.
        dbapi_connection.set_authorizer(_read_only)

    return engine


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
