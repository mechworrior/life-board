import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings

API_DIR = Path(__file__).resolve().parent.parent


def _clear_caches() -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _clear_caches()
    yield tmp_path
    _clear_caches()


def test_upgrade_head_creates_database(data_dir: Path) -> None:
    config = Config(toml_file=str(API_DIR / "pyproject.toml"))
    command.upgrade(config, "head")

    db_file = data_dir / "lifeboard.db"
    assert db_file.exists()
    head = ScriptDirectory.from_config(config).get_current_head()
    with sqlite3.connect(db_file) as conn:
        rows = conn.execute("select version_num from alembic_version").fetchall()
    assert rows == [(head,)]
