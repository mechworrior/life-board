import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import Column, Integer, Table
from sqlmodel import SQLModel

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
