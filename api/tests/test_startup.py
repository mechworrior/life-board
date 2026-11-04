import base64
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel
from starlette.websockets import WebSocketDisconnect

from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE, hash_token
from lifeboard.core.auth_models import CoreSession, utcnow
from lifeboard.core.db import get_engine
from lifeboard.core.settings import (
    ConfigError,
    Settings,
    get_settings,
    require_config,
    require_secrets,
)
from lifeboard.main import create_app
from tests.fakes import raw_routes_plugin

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


@pytest.mark.parametrize(
    ("secret", "token"),
    [
        (GOOD + "A", GOOD + "B"),
        ("A" + GOOD, "B" + GOOD),
        (GOOD[:17] + "-" * 11 + "XYZW", GOOD[:17] + "=" * 11 + "QRST"),  # 17 of 32 shared
        ("X" + GOOD[::-1], "y" + GOOD[::-1].upper()),
    ],
)
def test_near_duplicate_secrets_are_refused(secret: str, token: str) -> None:
    with pytest.raises(ConfigError, match="too similar"):
        require_secrets(Settings(session_secret=secret, mcp_token=token))


def test_half_shared_prefix_is_accepted() -> None:
    require_secrets(Settings(session_secret=GOOD[:16] + "ABCDEFGHIJKLMNOP", mcp_token=GOOD))


def test_independent_random_secrets_are_accepted() -> None:
    for _ in range(500):
        s = Settings(session_secret=secrets.token_urlsafe(32), mcp_token=secrets.token_urlsafe(32))
        require_secrets(s)


def _micros_from_now() -> int:
    return (utcnow() + timedelta(minutes=5) - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(
        microseconds=1
    )


def _empty_key_mac(data: bytes) -> str:
    digest = hmac.new(b"", data, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def test_without_lifespan_empty_secrets_never_serve(monkeypatch: pytest.MonkeyPatch) -> None:
    # e.g. uvicorn --lifespan off: the startup check never runs.
    monkeypatch.setenv("SESSION_SECRET", "")
    get_settings.cache_clear()
    SQLModel.metadata.create_all(get_engine())
    raw = "forged"
    with Session(get_engine()) as db:
        now = utcnow()
        db.add(
            CoreSession(
                token_hash=hash_token(raw),
                created_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(days=1),
            )
        )
        db.commit()
    # The flow key an empty SESSION_SECRET would give.
    flow_key = hmac.new(b"", b"lifeboard-flow-v1", hashlib.sha256).digest()
    payload = (
        base64.urlsafe_b64encode(
            json.dumps({"kind": "login", "challenge": "AA", "exp": _micros_from_now()}).encode()
        )
        .decode()
        .rstrip("=")
    )
    flow_mac = (
        base64.urlsafe_b64encode(hmac.new(flow_key, payload.encode(), hashlib.sha256).digest())
        .decode()
        .rstrip("=")
    )

    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    client.headers[CSRF_HEADER] = "1"
    client.cookies.set(SESSION_COOKIE, f"{raw}.{_empty_key_mac(raw.encode())}")
    responses = [
        client.get("/api/auth/me"),
        client.get("/api/plugins"),
        client.post("/api/auth/login/begin"),
        client.post(
            "/api/auth/login/finish",
            json={
                "flowId": f"{payload}.{flow_mac}",
                "credential": {
                    "id": "c",
                    "rawId": "c",
                    "type": "public-key",
                    "response": {"clientDataJSON": "", "authenticatorData": "", "signature": ""},
                },
            },
        ),
    ]
    assert [r.status_code for r in responses] == [500] * 4


@pytest.mark.parametrize("path", ["/", "/api/health"])
def test_without_lifespan_a_bad_public_url_never_serves(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    monkeypatch.setenv("PUBLIC_URL", "localhost")
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="https://testserver")  # no `with`: no lifespan
    assert client.get(path).status_code == 500


@pytest.mark.parametrize(
    ("name", "value"), [("SESSION_SECRET", ""), ("MCP_TOKEN", "short"), ("PUBLIC_URL", "localhost")]
)
def test_without_lifespan_websockets_close_on_bad_config(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    client = TestClient(create_app([raw_routes_plugin()]), base_url="https://testserver")
    with (
        pytest.raises(WebSocketDisconnect) as e,
        client.websocket_connect("/api/raw/ws", headers={"Origin": "https://localhost"}),
    ):
        pass
    assert e.value.code == 1011
