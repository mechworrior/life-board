"""Database engine and session dependency."""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine

from lifeboard.core.settings import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return create_engine(settings.database_url)


@lru_cache
def get_summary_engine() -> Engine:
    """Read-only engine for plugin summaries: a write raises instead of taking the lock."""
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(settings.database_url, poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _query_only(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA query_only=ON")
        cursor.close()

    return engine


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
