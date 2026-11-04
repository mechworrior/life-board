import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lifeboard.core.settings import ConfigError, Settings, get_settings, require_secrets
from lifeboard.main import create_app

API_DIR = Path(__file__).resolve().parent.parent
GOOD = "x" * 32


@pytest.mark.parametrize(
    ("secret", "token", "match"),
    [
        (None, GOOD + "m", "SESSION_SECRET"),
        ("", GOOD + "m", "SESSION_SECRET"),
        ("   " * 20, GOOD + "m", "SESSION_SECRET"),
        ("short", GOOD + "m", "SESSION_SECRET"),
        (GOOD + "s", None, "MCP_TOKEN"),
        (GOOD + "s", "", "MCP_TOKEN"),
        (GOOD + "s", "x" * 31, "MCP_TOKEN"),
        (GOOD, GOOD, "differ"),
    ],
)
def test_startup_refuses_bad_secrets(
    monkeypatch: pytest.MonkeyPatch, secret: str | None, token: str | None, match: str
) -> None:
    for name, value in (("SESSION_SECRET", secret), ("MCP_TOKEN", token)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match=match), TestClient(create_app()):
        pass


def test_error_says_how_to_generate() -> None:
    with pytest.raises(ConfigError, match=r"secrets\.token_urlsafe\(32\)"):
        require_secrets(Settings(session_secret="", mcp_token=GOOD))


def test_startup_succeeds_with_secrets() -> None:
    with TestClient(create_app()) as client:
        assert client.get("/api/health").status_code == 200


def test_import_and_openapi_work_without_secrets() -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("SESSION_SECRET", "MCP_TOKEN")}
    code = "from lifeboard.main import app; assert '/api/health' in app.openapi()['paths']"
    subprocess.run([sys.executable, "-c", code], env=env, cwd=API_DIR, check=True)
