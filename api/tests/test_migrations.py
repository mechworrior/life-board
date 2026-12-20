import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import Column, Integer, Table
from sqlmodel import SQLModel

from lifeboard import cli
from lifeboard.core.db import SCHEMA_HEAD, get_engine, require_migrated
from lifeboard.core.settings import ConfigError, get_settings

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


ROUND_2_REV = "f33490c21f62"  # edited in place by add7d43 to add reset_passkeys
SESSION_CREDENTIAL_REV = "9c1e4d7a2b60"  # head at e59f54f


def _use_data_dir(monkeypatch: pytest.MonkeyPatch, path: Path) -> Path:
    monkeypatch.setenv("DATA_DIR", str(path))
    get_settings.cache_clear()
    get_engine.cache_clear()
    return path / "lifeboard.db"


def _drop_reset_passkeys(db_file: Path) -> None:
    """f33490c21f62 as it was at 4ad436e and 0eafce2: no reset_passkeys column."""
    engine = sa.create_engine(f"sqlite:///{db_file.as_posix()}")
    with engine.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        with ops.batch_alter_table("core_setup_token") as batch_op:
            batch_op.drop_column("reset_passkeys")
    engine.dispose()


def _with_rows(db_file: Path) -> None:
    with sqlite3.connect(db_file) as conn:
        conn.execute("insert into core_owner (id, user_handle) values (1, x'01')")
        conn.execute(
            "insert into core_setup_token (token_hash, expires_at)"
            " values ('h', '2026-01-01 00:00:00')"
        )


def _state_fresh(config: Config, db_file: Path) -> None:
    command.upgrade(config, "head")


def _state_released(config: Config, db_file: Path) -> None:
    command.upgrade(config, AUTH_TABLES_REV)
    _with_rows(db_file)


def _state_round_2_without_column(config: Config, db_file: Path) -> None:
    command.upgrade(config, ROUND_2_REV)
    _drop_reset_passkeys(db_file)
    _with_rows(db_file)


def _state_round_2(config: Config, db_file: Path) -> None:
    command.upgrade(config, ROUND_2_REV)
    _with_rows(db_file)


def _state_session_credential(config: Config, db_file: Path) -> None:
    command.upgrade(config, SESSION_CREDENTIAL_REV)
    _with_rows(db_file)


def _state_session_credential_without_column(config: Config, db_file: Path) -> None:
    """A 4ad436e/0eafce2 database later upgraded at 838642a..e59f54f."""
    _state_round_2_without_column(config, db_file)
    command.upgrade(config, SESSION_CREDENTIAL_REV)


HISTORICAL_STATES: dict[str, Callable[[Config, Path], None]] = {
    "fresh": _state_fresh,
    "b91ecdd": _state_released,
    "4ad436e-0eafce2": _state_round_2_without_column,
    "add7d43-e59f54f": _state_round_2,
    "e59f54f-head": _state_session_credential,
    "4ad436e-then-e59f54f": _state_session_credential_without_column,
}


def _schema(db_file: Path) -> dict[str, Any]:
    engine = sa.create_engine(f"sqlite:///{db_file.as_posix()}")
    inspector = sa.inspect(engine)
    schema = {
        table: {
            "columns": sorted(
                (c["name"], str(c["type"]), c["nullable"], c["default"])
                for c in inspector.get_columns(table)
            ),
            "pk": inspector.get_pk_constraint(table)["constrained_columns"],
            "indexes": sorted(
                (i["name"], tuple(i["column_names"]), i["unique"])
                for i in inspector.get_indexes(table)
            ),
            "unique": sorted(
                tuple(u["column_names"]) for u in inspector.get_unique_constraints(table)
            ),
            "checks": sorted(
                (c["name"], " ".join(c["sqltext"].split()))
                for c in inspector.get_check_constraints(table)
            ),
            "fks": inspector.get_foreign_keys(table),
        }
        for table in inspector.get_table_names()
    }
    engine.dispose()
    return schema


@pytest.mark.parametrize("state", HISTORICAL_STATES)
def test_every_historical_database_upgrades_to_the_fresh_schema(
    state: str, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config()
    expected_file = _use_data_dir(monkeypatch, data_dir / "fresh")
    command.upgrade(config, "head")
    expected = _schema(expected_file)

    db_file = _use_data_dir(monkeypatch, data_dir / "old")
    HISTORICAL_STATES[state](config, db_file)
    command.upgrade(config, "head")
    assert _schema(db_file) == expected
    command.check(config)


@pytest.mark.parametrize("state", ["4ad436e-0eafce2", "4ad436e-then-e59f54f"])
def test_reset_token_issued_after_upgrading_a_database_without_the_column(
    state: str, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config()
    HISTORICAL_STATES[state](config, data_dir / "lifeboard.db")
    command.upgrade(config, "head")
    cli.main(["issue-setup-token", "--reset-passkeys"])
    assert capsys.readouterr().out.strip()
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        rows = conn.execute("select token_hash, reset_passkeys from core_setup_token").fetchall()
    assert sorted(r[1] for r in rows) == [0, 1]


@pytest.mark.parametrize("rev", [ROUND_2_REV, SESSION_CREDENTIAL_REV])
def test_upgrade_keeps_a_pending_reset_token(rev: str, data_dir: Path) -> None:
    # 17d9e7cda4f4 must leave an existing column alone: re-adding it would reset the flag.
    config = _config()
    command.upgrade(config, rev)
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute(
            "insert into core_setup_token (token_hash, expires_at, reset_passkeys)"
            " values ('h', '2026-01-01 00:00:00', 1)"
        )
    command.upgrade(config, "head")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        rows = conn.execute("select token_hash, reset_passkeys from core_setup_token").fetchall()
    assert rows == [("h", 1)]


def test_env_loads_plugin_registry(data_dir: Path) -> None:
    # Plugin tables must be in SQLModel.metadata when Alembic runs env.py.
    script = f"""
import sys
from alembic import command
from alembic.config import Config
command.upgrade(Config(toml_file={str(API_DIR / "pyproject.toml")!r}), "head")
print("lifeboard.core.registry" in sys.modules)
"""
    env = {**os.environ, "DATA_DIR": str(data_dir)}
    out = subprocess.run(
        [sys.executable, "-c", script], cwd=API_DIR, env=env, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "True"


def test_autogenerate_sees_new_plugin_table(data_dir: Path) -> None:
    config = Config(toml_file=str(API_DIR / "pyproject.toml"))
    command.upgrade(config, "head")
    command.check(config)  # control: nothing pending

    table = Table("zz_things", SQLModel.metadata, Column("id", Integer, primary_key=True))
    try:
        with pytest.raises(CommandError, match="New upgrade operations detected"):
            command.check(config)
    finally:
        SQLModel.metadata.remove(table)


def test_autogenerate_ignores_tables_only_in_the_database(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A plugin's FTS5 index is made in a migration with op.execute; it and its shadow tables
    # are not in the metadata, and autogenerate must not drop them.
    config = Config(toml_file=str(API_DIR / "pyproject.toml"))
    command.upgrade(config, "head")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute("create virtual table _scratch_fts using fts5(body)")
        tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    assert {"_scratch_fts", "_scratch_fts_data", "_scratch_fts_config"} <= tables  # control
    command.check(config)
    assert not capsys.readouterr().err  # FTS5 and its shadow tables are skipped quietly

    table = Table("zz_things", SQLModel.metadata, Column("id", Integer, primary_key=True))
    try:
        with pytest.raises(CommandError, match="New upgrade operations detected"):
            command.check(config)
    finally:
        SQLModel.metadata.remove(table)


def test_autogenerate_warns_about_a_leftover_table(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A removed model's table, or the old one after a rename, is skipped: say so.
    config = Config(toml_file=str(API_DIR / "pyproject.toml"))
    command.upgrade(config, "head")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute("create table old_things (id integer primary key)")
    command.check(config)
    err = capsys.readouterr().err
    assert err == "autogenerate skips table 'old_things': in the database only\n"


def _alembic_check(data_dir: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATA_DIR": str(data_dir)}
    return subprocess.run(
        [sys.executable, "-m", "alembic", "check"],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
    )


def test_cli_prints_the_leftover_table_warning(data_dir: Path) -> None:
    # caplog attaches its own handler; the real CLI has none configured.
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute("create table old_things (id integer primary key)")
    out = _alembic_check(data_dir)
    assert out.returncode == 0, out.stderr
    assert "old_things" in out.stderr


def test_fts_skip_matches_shadow_suffixes_only(data_dir: Path) -> None:
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with sqlite3.connect(data_dir / "lifeboard.db") as conn:
        conn.execute("create virtual table _scratch_fts using fts5(body)")
        conn.execute("create virtual table _scratch_fts4 using fts4(body)")
        conn.execute("create virtual table geo using rtree(id, x0, x1)")
        conn.execute("create table _scratch_fts_old (id integer primary key)")
    out = _alembic_check(data_dir)
    assert out.returncode == 0, out.stderr
    assert "_scratch_fts_old" in out.stderr
    quiet_names = [
        "_scratch_fts",
        *(f"_scratch_fts_{s}" for s in ("data", "idx", "content", "docsize", "config")),
        "_scratch_fts4",
        *(f"_scratch_fts4_{s}" for s in ("content", "segments", "segdir", "docsize", "stat")),
        *(f"geo{s}" for s in ("", "_node", "_parent", "_rowid")),
    ]
    for quiet in quiet_names:
        assert f"'{quiet}'" not in out.stderr


def test_schema_head_matches_the_migrations() -> None:
    config = Config(toml_file=str(API_DIR / "pyproject.toml"))
    assert ScriptDirectory.from_config(config).get_current_head() == SCHEMA_HEAD


def test_upgraded_database_passes_the_startup_check(data_dir: Path) -> None:
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    require_migrated(get_settings())


def test_database_behind_head_is_refused(data_dir: Path) -> None:
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "9c1e4d7a2b60")
    with pytest.raises(ConfigError, match=rf"9c1e4d7a2b60.*{SCHEMA_HEAD}.*make migrate"):
        require_migrated(get_settings())
