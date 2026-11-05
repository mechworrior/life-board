"""Alembic environment; the database URL comes from lifeboard settings."""

import sys

from alembic import context
from sqlalchemy import create_engine, event, pool
from sqlmodel import SQLModel

import lifeboard.core.auth_models  # noqa: F401  (core auth tables)
import lifeboard.core.plugin  # noqa: F401  (ensures plugin contract models are loaded)
import lifeboard.core.registry  # noqa: F401  (registers plugin tables in SQLModel.metadata)
from lifeboard.core.db import ensure_wal
from lifeboard.core.settings import get_settings

config = context.config
target_metadata = SQLModel.metadata
# FTS3/4, FTS5 and rtree shadow tables.
_SHADOW = (
    "_data",
    "_idx",
    "_content",
    "_docsize",
    "_config",
    "_segments",
    "_segdir",
    "_stat",
    "_node",
    "_parent",
    "_rowid",
)


def _is_fts(name: str) -> bool:
    """A virtual table or one of its shadow tables (<name>_data, _config, ...)."""
    if context.is_offline_mode():
        return False
    rows = context.get_bind().exec_driver_sql(
        "select name from sqlite_master where sql like 'CREATE VIRTUAL TABLE%'"
    )
    return any(name == v or name in {v + s for s in _SHADOW} for (v,) in rows)


def include_object(_object, name, type_, reflected, compare_to) -> bool:
    """Leave alone tables that exist only in the database.

    They are FTS5/virtual tables (and their shadow tables) made in a migration with
    op.execute, or the tables of a removed plugin: dropping those loses data, so write that
    drop by hand.
    """
    if type_ == "table" and reflected and compare_to is None:
        if not _is_fts(name):
            # Not logging: the CLI configures no handler, so a warning would be silent.
            print(f"autogenerate skips table {name!r}: in the database only", file=sys.stderr)
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    connectable = create_engine(settings.database_url, poolclass=pool.NullPool)
    # A fresh volume's file is created here: make it WAL from the start, like the app does.
    event.listen(connectable, "connect", lambda dbapi_connection, _: ensure_wal(dbapi_connection))
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
