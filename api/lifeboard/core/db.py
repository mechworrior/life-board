"""Database engine and session dependency."""

import contextlib
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextvars import ContextVar
from functools import lru_cache

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine

from lifeboard.core.settings import ConfigError, Settings, get_settings

# The latest Alembic revision; tests/test_migrations.py fails if a new one isn't named here.
# Code, not the scripts, because the Docker image ships migrations outside the package.
SCHEMA_HEAD = "1bf00b6d6409"


def require_migrated(settings: Settings) -> None:
    """Refuse a database that `alembic upgrade head` hasn't brought to SCHEMA_HEAD, without
    creating the file: else the first request is a 500 ("no such table")."""
    path = settings.data_dir / "lifeboard.db"
    revision = None
    if path.is_file():
        try:
            connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
            try:
                rows = connection.execute("SELECT version_num FROM alembic_version").fetchall()
            finally:
                connection.close()
            revision = rows[0][0] if len(rows) == 1 else None
        except sqlite3.Error:
            pass
    if revision != SCHEMA_HEAD:
        raise ConfigError(
            f"The database in DATA_DIR ({settings.data_dir}) is not migrated (at "
            f"{revision or 'no revision'}, need {SCHEMA_HEAD}): run `make migrate` "
            "(alembic upgrade head) first. Docker runs it on start."
        )


# Statements a summary connection may run: reads, and the transaction control the session uses.
_READ_ACTIONS = {
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
    sqlite3.SQLITE_TRANSACTION,
    sqlite3.SQLITE_SAVEPOINT,
}


# Pragmas whose argument only names what to describe.
_SCHEMA_PRAGMAS = {
    "foreign_key_list",
    "index_info",
    "index_list",
    "index_xinfo",
    "table_info",
    "table_list",
    "table_xinfo",
}
# Pragmas that only read when given no value (`PRAGMA query_only`, not `... = OFF`).
_VALUE_PRAGMAS = {
    "application_id",
    "data_version",
    "encoding",
    "foreign_keys",
    "journal_mode",
    "page_count",
    "page_size",
    "query_only",
    "read_uncommitted",
    "schema_version",
    "user_version",
}


def _read_only(action: int, arg1: str | None, arg2: str | None, *_: str | None) -> int:
    if action in _READ_ACTIONS:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        name = (arg1 or "").lower()
        if name in _SCHEMA_PRAGMAS or (name in _VALUE_PRAGMAS and arg2 is None):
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


class OpenConnections:
    """The raw connections one summary call has open, so another thread can interrupt them."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: list[sqlite3.Connection] = []

    def add(self, dbapi_connection: sqlite3.Connection) -> None:
        with self._lock:
            self._open.append(dbapi_connection)

    def discard(self, dbapi_connection: sqlite3.Connection) -> None:
        with self._lock:
            if dbapi_connection in self._open:
                self._open.remove(dbapi_connection)

    def interrupt(self) -> None:
        """Abort their running statements (ending the read that pins the WAL)."""
        # Under the lock: the close listener discards a connection before closing it.
        with self._lock:
            for dbapi_connection in self._open:
                with contextlib.suppress(sqlite3.ProgrammingError):
                    dbapi_connection.interrupt()


# Set by the summary worker thread; connections it opens register here.
summary_connections: ContextVar[OpenConnections | None] = ContextVar(
    "summary_connections", default=None
)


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
        if (connections := summary_connections.get()) is not None:
            connections.add(dbapi_connection)

    @event.listens_for(engine, "close")
    def _closed(dbapi_connection, _record) -> None:
        if (connections := summary_connections.get()) is not None:
            connections.discard(dbapi_connection)

    return engine


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
