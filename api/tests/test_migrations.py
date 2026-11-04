import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

API_DIR = Path(__file__).resolve().parent.parent


def test_upgrade_head_creates_database(data_dir: Path) -> None:
    config = Config(toml_file=str(API_DIR / "pyproject.toml"))
    command.upgrade(config, "head")

    db_file = data_dir / "lifeboard.db"
    assert db_file.exists()
    head = ScriptDirectory.from_config(config).get_current_head()
    with sqlite3.connect(db_file) as conn:
        rows = conn.execute("select version_num from alembic_version").fetchall()
    assert rows == [(head,)]


def test_env_imports_plugin_registry() -> None:
    # Plugin tables must be in SQLModel.metadata when Alembic runs.
    source = (API_DIR / "migrations" / "env.py").read_text(encoding="utf-8")
    assert "import lifeboard.core.registry" in source


def test_upgrade_head_creates_auth_tables(data_dir: Path) -> None:
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        names = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    assert {
        "core_credential",
        "core_owner",
        "core_session",
        "core_used_flow",
        "core_setup_token",
    } <= names


def test_single_head() -> None:
    config = Config(toml_file=str(API_DIR / "pyproject.toml"))
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1


def test_env_imports_auth_models() -> None:
    source = (API_DIR / "migrations" / "env.py").read_text(encoding="utf-8")
    assert "import lifeboard.core.auth_models" in source


def test_core_owner_holds_one_row(data_dir: Path) -> None:
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute("insert into core_owner (id, user_handle) values (1, x'00')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("insert into core_owner (id, user_handle) values (2, x'00')")
