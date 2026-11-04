"""Database engine and session dependency."""

import sqlite3
import threading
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


# Engines are first built from concurrent worker threads; switching to WAL is not retried.
_init_lock = threading.Lock()


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(settings.database_url)
    # WAL: readers (summaries, possibly hung) never block writers. The mode is stored in the
    # file, so every later connection, Alembic's included, uses it. synchronous stays FULL.
    with _init_lock, engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")
    return engine


@lru_cache
def get_summary_engine() -> Engine:
    """Read-only engine for plugin summaries: a write raises instead of taking the lock."""
    settings = get_settings()
    get_engine()  # creates the file in WAL mode before a read-only connection opens it
    # NullPool: every summary gets a fresh connection, closed when its session ends.
    engine = create_engine(settings.database_url, poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _query_only(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA query_only=ON")
        cursor.close()
        # query_only alone can be switched off again; the authorizer refuses that and any write.
        dbapi_connection.set_authorizer(_read_only)

    return engine


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
