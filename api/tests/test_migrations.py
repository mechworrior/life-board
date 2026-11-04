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


AUTH_TABLES_REV = "70171a5ce8cc"  # as released at b91ecdd; never edit it again


def _config() -> Config:
    return Config(toml_file=str(API_DIR / "pyproject.toml"))


def test_check_is_clean_at_head() -> None:
    config = _config()
    command.upgrade(config, "head")
    command.check(config)  # raises if the models and the migrations disagree


def test_upgrade_from_released_auth_tables(data_dir: Path) -> None:
    config = _config()
    command.upgrade(config, AUTH_TABLES_REV)
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute(
            "insert into core_auth_challenge (flow_id, kind, challenge, expires_at)"
            " values ('f', 'login', x'00', '2026-01-01 00:00:00')"
        )
        conn.execute("insert into core_owner (id, user_handle) values (1, x'01')")
        conn.execute(
            "insert into core_setup_token (token_hash, expires_at)"
            " values ('h', '2026-01-01 00:00:00')"
        )
    command.upgrade(config, "head")
    command.check(config)

    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        names = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
        assert "core_auth_challenge" not in names
        assert "core_used_flow" in names
        assert conn.execute("select id, user_handle from core_owner").fetchall() == [(1, b"\x01")]
        assert conn.execute("select reset_passkeys from core_setup_token").fetchall() == [(0,)]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("insert into core_owner (id, user_handle) values (2, x'00')")


def test_upgrade_keeps_sessions_untied(data_dir: Path) -> None:
    config = _config()
    command.upgrade(config, "f33490c21f62")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute(
            "insert into core_session (token_hash, created_at, last_seen_at, expires_at)"
            " values ('h', '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-02-01 00:00:00')"
        )
    command.upgrade(config, "head")
    command.check(config)
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        rows = conn.execute("select token_hash, credential_id from core_session").fetchall()
    assert rows == [("h", None)]


def test_downgrade_to_base(data_dir: Path) -> None:
    config = _config()
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        names = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    assert names <= {"alembic_version"}
