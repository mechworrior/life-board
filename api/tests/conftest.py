from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlmodel import SQLModel

import lifeboard.core.auth_models  # noqa: F401
from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings

TEST_SESSION_SECRET = "session-secret-abcdefghijklmnopqrstuvwxyz"
TEST_MCP_TOKEN = "mcp-token-ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"


def _clear_caches() -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_SECRET", TEST_SESSION_SECRET)
    monkeypatch.setenv("MCP_TOKEN", TEST_MCP_TOKEN)
    _clear_caches()
    yield tmp_path
    _clear_caches()


@pytest.fixture
def tables() -> None:
    SQLModel.metadata.create_all(get_engine())
