from collections.abc import Iterator
from pathlib import Path

import pytest

from lifeboard.core import plugin_routes
from lifeboard.core.db import get_engine, get_summary_engine
from lifeboard.core.settings import get_settings


def _clear_caches() -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_summary_engine.cache_clear()


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _clear_caches()
    plugin_routes.reset_inflight()
    yield tmp_path
    plugin_routes.reset_inflight()
    _clear_caches()
