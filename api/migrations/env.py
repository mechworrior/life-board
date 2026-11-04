"""Alembic environment; the database URL comes from lifeboard settings."""

from alembic import context
from sqlalchemy import create_engine, pool
from sqlmodel import SQLModel

import lifeboard.core.auth_models  # noqa: F401  (core auth tables)
import lifeboard.core.plugin  # noqa: F401  (ensures plugin contract models are loaded)
import lifeboard.core.registry  # noqa: F401  (registers plugin tables in SQLModel.metadata)
from lifeboard.core.settings import get_settings

config = context.config
target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    connectable = create_engine(settings.database_url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
