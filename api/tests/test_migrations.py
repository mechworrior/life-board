import sqlite3
from pathlib import Path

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
