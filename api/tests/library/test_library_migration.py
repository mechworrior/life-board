import sqlite3
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine
from sqlmodel import SQLModel

import lifeboard.plugins.library.models  # noqa: F401
from lifeboard.core.settings import get_settings

API_DIR = Path(__file__).resolve().parents[2]


def _library_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("select name from sqlite_master where name like 'library_%'").fetchall()
    return {r[0] for r in rows}


def test_upgrade_creates_tables_and_fts(library_session) -> None:
    with sqlite3.connect(get_settings().data_dir / "lifeboard.db") as conn:
        names = _library_tables(conn)
    assert {
        "library_items",
        "library_collections",
        "library_item_collections",
        "library_lookup_cache",
        "library_items_fts",
    } <= names


def test_models_match_migration(library_session) -> None:
    engine = create_engine(f"sqlite:///{(get_settings().data_dir / 'lifeboard.db').as_posix()}")

    def include_object(obj, name, type_, reflected, compare_to) -> bool:
        if type_ == "table":
            return bool(name) and name.startswith("library_") and "_fts" not in name
        return True

    with engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"compare_type": True, "include_object": include_object}
        )
        diffs = compare_metadata(ctx, SQLModel.metadata)
    engine.dispose()
    assert [d for d in diffs if "library_" in repr(d)] == []


def test_downgrade_drops_library_tables(library_session) -> None:
    library_session.close()
    command.downgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "25fe0203a888")
    with sqlite3.connect(get_settings().data_dir / "lifeboard.db") as conn:
        assert _library_tables(conn) == set()
