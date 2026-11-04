import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lifeboard.core.settings import (
    ConfigError,
    Settings,
    get_settings,
    require_config,
    require_secrets,
)
from lifeboard.main import create_app

API_DIR = Path(__file__).resolve().parent.parent
GOOD = "abcdefghijklmnopqrstuvwxyz012345"  # 32 distinct characters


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
        (GOOD, f"  {GOOD}\n", "differ"),
        ("a" * 32, GOOD + "m", "SESSION_SECRET"),
        (GOOD + "s", "ab" * 20, "MCP_TOKEN"),
        ("abcdefghijklmno" * 3, GOOD + "m", "SESSION_SECRET"),  # 15 distinct
        (" " * 10 + GOOD[:31] + " " * 10, GOOD + "m", "SESSION_SECRET"),
        (GOOD + "s", GOOD + "é", "MCP_TOKEN.*printable ASCII"),
        (GOOD + "é", GOOD + "m", "SESSION_SECRET.*printable ASCII"),
        (GOOD + " s", GOOD + "m", "SESSION_SECRET.*printable ASCII"),
        (GOOD + "s", GOOD + "\tm", "MCP_TOKEN.*printable ASCII"),
        (GOOD, GOOD + "m", "contain"),
        (GOOD + "-extra", GOOD, "contain"),
        ("xx" + GOOD + "yy", GOOD + "y", "contain"),
        (GOOD, GOOD.upper(), "differ"),
        (GOOD + "s", "Q" + GOOD.upper() + "S", "contain"),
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


def test_sixteen_distinct_characters_is_enough() -> None:
    require_secrets(Settings(session_secret="abcdefghijklmnop" * 2, mcp_token=GOOD))


def test_runtime_secrets_are_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", f"  {GOOD}s\n")
    monkeypatch.setenv("MCP_TOKEN", f"\t{GOOD}m ")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.session_secret == GOOD + "s"
    assert settings.mcp_token == GOOD + "m"
    assert Settings(session_secret=" x ", mcp_token=" y ").session_secret == "x"


@pytest.mark.parametrize(
    ("public_url", "origin", "rp_id"),
    [
        ("https://user@host:8443", "https://host:8443", "host"),
        ("https://user:pw@life.example", "https://life.example", "life.example"),
        ("https://localhost", "https://localhost", "localhost"),
    ],
)
def test_origin_drops_userinfo(public_url: str, origin: str, rp_id: str) -> None:
    settings = Settings(public_url=public_url)
    assert settings.origin == origin
    assert settings.rp_id == rp_id


def test_printable_ascii_bounds_are_accepted() -> None:
    require_secrets(Settings(session_secret="!" + GOOD + "~", mcp_token=GOOD[::-1] + "m"))


@pytest.mark.parametrize(
    ("public_url", "origin", "rp_id"),
    [
        ("https://localhost:443", "https://localhost", "localhost"),
        ("HTTPS://LifeBoard.Example.COM", "https://lifeboard.example.com", "lifeboard.example.com"),
        ("https://bücher.example", "https://xn--bcher-kva.example", "xn--bcher-kva.example"),
        ("https://host:8443/some/path?q", "https://host:8443", "host"),
        ("https://host/#frag", "https://host", "host"),
        ("http://localhost:8300", "http://localhost:8300", "localhost"),
        ("http://127.0.0.1:80", "http://127.0.0.1", "127.0.0.1"),
        ("http://[::1]:8300", "http://[::1]:8300", "::1"),
        ("  https://localhost  ", "https://localhost", "localhost"),
    ],
)
def test_public_url_is_normalised(public_url: str, origin: str, rp_id: str) -> None:
    settings = Settings(public_url=public_url)
    require_config(settings)
    assert settings.origin == origin
    assert settings.rp_id == rp_id


@pytest.mark.parametrize(
    "public_url",
    [
        "http://example.com",
        "localhost",
        "localhost:8300",
        "ftp://x",
        "https://",
        "",
        "https://host:99999",
        "https://bad..label",
    ],
)
def test_bad_public_url_is_refused(public_url: str) -> None:
    with pytest.raises(ConfigError, match="PUBLIC_URL"):
        require_config(Settings(public_url=public_url))


def test_startup_refuses_bad_public_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_URL", "localhost")
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="PUBLIC_URL"), TestClient(create_app()):
        pass
