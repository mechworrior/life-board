import asyncio
import base64
import hashlib
import hmac
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Response
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session, select
from starlette.routing import BaseRoute, Mount, Route, WebSocketRoute
from starlette.types import Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from lifeboard.core import auth
from lifeboard.core.auth import (
    CSRF_HEADER,
    PUBLIC_API_PATHS,
    SESSION_COOKIE,
    create_session,
    delete_session,
    resolve_session,
    set_session_cookie,
)
from lifeboard.core.auth_models import CoreCredential, CoreSession, utcnow
from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings
from lifeboard.main import create_app
from tests.clients import BASE_URL, anon_client, auth_client
from tests.conftest import TEST_MCP_TOKEN, TEST_SESSION_SECRET
from tests.fakes import FakePlugin, raw_routes_plugin

API_DIR = Path(__file__).resolve().parent.parent


def _all_routes(app: FastAPI) -> list[tuple[str, str, set[str]]]:
    """(kind, path, methods) for every route, walking included routers and mounts."""
    flat: list[BaseRoute] = []
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            for c in route.effective_route_contexts():
                if c.starlette_route is None:  # APIRoute: the context carries the prefixed path
                    flat.append(APIRoute(c.path_format, c.endpoint, methods=list(c.methods)))
                else:
                    flat.append(c.starlette_route)
        else:
            flat.append(route)
    out = []
    for route in flat:
        if isinstance(route, WebSocketRoute | APIWebSocketRoute):
            out.append(("ws", route.path_format, set()))
        elif isinstance(route, Route):
            out.append(("http", route.path_format, set(route.methods or ())))
        elif isinstance(route, Mount):
            out.append(("http", route.path_format, {"GET", "POST"}))
        else:
            raise AssertionError(f"unhandled route type {type(route)!r}")
    return out


def _api_routes(app: FastAPI) -> list[tuple[str, set[str]]]:
    return [(p, m) for kind, p, m in _all_routes(app) if kind == "http" and p.startswith("/api")]


def _protected_requests(app: FastAPI) -> list[tuple[str, str]]:
    out = []
    for path, methods in _api_routes(app):
        if path in PUBLIC_API_PATHS:
            continue
        url = re.sub(r"\{[^}]+\}", "anything", path)
        out += [(method, url) for method in sorted(methods)]
    return out


@pytest.mark.parametrize(
    "plugins", [None, [FakePlugin("x")], [raw_routes_plugin()]], ids=["registry", "fake", "raw"]
)
def test_every_non_public_api_route_requires_auth(plugins: list | None) -> None:
    app = create_app(plugins)
    requests = _protected_requests(app)
    urls = {url for _, url in requests}
    assert {"/api/plugins", "/api/summaries", "/api/auth/me"} <= urls
    client = anon_client(app)
    for method, url in requests:
        response = client.request(method, url, headers={"X-Lifeboard-CSRF": "1"})
        assert response.status_code == 401, (method, url)
        if method != "HEAD":
            assert response.json() == {"detail": "Not authenticated"}
    for kind, path, _ in _all_routes(app):
        if kind == "ws":
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(path):
                pass


def test_route_walk_sees_raw_routes() -> None:
    routes = {(kind, path) for kind, path, _ in _all_routes(create_app([raw_routes_plugin()]))}
    assert {
        ("http", "/api/raw/ping"),
        ("http", "/api/raw/raw"),
        ("http", "/api/raw/mounted/{path}"),
        ("http", "/api/raw/echo"),
        ("ws", "/api/raw/ws"),
    } <= routes


def test_raw_routes_need_a_session() -> None:
    app = create_app([raw_routes_plugin()])
    anon = anon_client(app)
    assert anon.get("/api/raw/raw").status_code == 401
    assert anon.get("/api/raw/mounted/x").status_code == 401
    with pytest.raises(WebSocketDisconnect), anon.websocket_connect("/api/raw/ws"):
        pass
    authed = auth_client(app)
    assert authed.get("/api/raw/raw").text == "raw"
    assert authed.get("/api/raw/mounted/x").json() == {"mounted": "/api/raw/mounted/x"}
    with authed.websocket_connect("/api/raw/ws", headers={"Origin": "https://localhost"}) as ws:
        assert ws.receive_text() == "hi"


def test_malformed_body_on_protected_post_is_401() -> None:
    client = anon_client(create_app([raw_routes_plugin()]))
    response = client.post(
        "/api/raw/echo",
        content=b"{not json",
        headers={"X-Lifeboard-CSRF": "1", "Content-Type": "application/json"},
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


@pytest.mark.parametrize("path", ["/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"])
def test_docs_need_a_session(path: str) -> None:
    app = create_app()
    assert anon_client(app).get(path).status_code == 401
    assert auth_client(app).get(path).status_code == 200


@pytest.mark.parametrize("path", ["/docs/", "/docs/oauth2-redirect/", "/redoc/", "/openapi.json/"])
def test_docs_with_a_trailing_slash_need_a_session(path: str) -> None:
    # Routing would answer the anonymous caller with a 307 to the path without the slash.
    app = create_app()
    assert anon_client(app).get(path, follow_redirects=False).status_code == 401
    signed_in = auth_client(app).get(path, follow_redirects=False)
    assert signed_in.status_code == 307
    assert signed_in.headers["location"].endswith(path.rstrip("/"))


def test_plugin_route_shadowing_public_template_is_protected() -> None:
    plugin = FakePlugin("x")

    @plugin.router.get("/api/health")
    async def sneaky() -> dict[str, str]:
        return {"leak": "yes"}

    app = create_app([plugin])
    assert "/api/x/api/health" in {path for path, _ in _api_routes(app)}
    assert anon_client(app).get("/api/x/api/health").status_code == 401


def test_public_allowlist_is_exact() -> None:
    assert (
        frozenset(
            {
                "/api/health",
                "/api/auth/register/begin",
                "/api/auth/register/finish",
                "/api/auth/login/begin",
                "/api/auth/login/finish",
                "/api/auth/logout",
            }
        )
        == PUBLIC_API_PATHS
    )


def test_health_is_public() -> None:
    assert anon_client(create_app()).get("/api/health").status_code == 200


def test_valid_session_is_accepted() -> None:
    assert auth_client(create_app()).get("/api/plugins").status_code == 200


def _sign(token: str) -> str:
    mac = hmac.new(TEST_SESSION_SECRET.encode(), token.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def _get_with_cookie(value: str) -> int:
    client = anon_client(create_app())
    client.cookies.set(SESSION_COOKIE, value)
    return client.get("/api/plugins").status_code


def test_tampered_signature_rejected(tables: None) -> None:
    with Session(get_engine()) as db:
        token, sig = create_session(db).split(".")
    assert _get_with_cookie(f"{token}.{sig}") == 200
    flipped = ("A" if sig[0] != "A" else "B") + sig[1:]
    assert _get_with_cookie(f"{token}.{flipped}") == 401
    assert _get_with_cookie(token) == 401
    assert _get_with_cookie("") == 401


@pytest.mark.parametrize("value", [b"\xe9.\xe9", b"\xff\xfe.x", b"\xed\xa0\x80.x"])
def test_non_utf8_cookie_bytes_are_401_not_500(tables: None, value: bytes) -> None:
    # Headers decode as latin-1, so no surrogate reaches .encode(); ED A0 80 is U+D800 in UTF-8.
    client = TestClient(create_app(), base_url=BASE_URL, raise_server_exceptions=False)
    cookie = {"Cookie": SESSION_COOKIE.encode() + b"=" + value, CSRF_HEADER: "1"}
    assert client.get("/api/plugins", headers=cookie).status_code == 401
    assert client.post("/api/auth/logout", headers=cookie).status_code == 204


def test_unknown_session_rejected(tables: None) -> None:
    token = secrets.token_urlsafe(32)
    assert _get_with_cookie(f"{token}.{_sign(token)}") == 401


def test_cookie_is_signed_with_session_secret(tables: None) -> None:
    with Session(get_engine()) as db:
        token, sig = create_session(db).split(".")
        assert sig == _sign(token)
        row = db.exec(select(CoreSession)).one()
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()


def test_session_of_a_deleted_passkey_is_rejected(tables: None) -> None:
    with Session(get_engine()) as db:
        db.add(
            CoreCredential(
                credential_id="gone",
                public_key=b"k",
                aaguid="a",
                credential_device_type="single_device",
                credential_backed_up=False,
                user_verified=True,
            )
        )
        db.commit()
        tied, untied = create_session(db, "gone"), create_session(db)
    assert _get_with_cookie(tied) == 200
    with Session(get_engine()) as db:
        db.delete(db.exec(select(CoreCredential)).one())
        db.commit()
    assert _get_with_cookie(tied) == 401
    assert _get_with_cookie(untied) == 200  # NULL: from before sessions were tied to a passkey
    with Session(get_engine()) as db:
        assert [r.credential_id for r in db.exec(select(CoreSession)).all()] == [None]


def _age_session(**changes: timedelta) -> str:
    with Session(get_engine()) as db:
        value = create_session(db)
        token_hash = hashlib.sha256(value.rpartition(".")[0].encode()).hexdigest()
        row = db.exec(select(CoreSession).where(CoreSession.token_hash == token_hash)).one()
        for field, delta in changes.items():
            setattr(row, field, getattr(row, field) - delta)
        db.add(row)
        db.commit()
    return value


def _session_rows() -> int:
    with Session(get_engine()) as db:
        return len(db.exec(select(CoreSession)).all())


def test_absolute_expiry(tables: None) -> None:
    value = _age_session(expires_at=auth.SESSION_MAX_AGE + timedelta(seconds=1))
    assert _get_with_cookie(value) == 401
    assert _session_rows() == 0


def test_idle_expiry(tables: None) -> None:
    value = _age_session(last_seen_at=auth.SESSION_IDLE + timedelta(seconds=1))
    assert _get_with_cookie(value) == 401
    assert _session_rows() == 0


def test_last_seen_bumped_only_after_resolution(tables: None) -> None:
    with Session(get_engine()) as db:
        value = create_session(db)
        first = resolve_session(db, value)
        assert first is not None
        seen = first.last_seen_at
        again = resolve_session(db, value)
        assert again is not None and again.last_seen_at == seen
        first.last_seen_at = seen - auth.LAST_SEEN_RESOLUTION - timedelta(seconds=1)
        db.add(first)
        db.commit()
        bumped = resolve_session(db, value)
        assert bumped is not None
        assert bumped.last_seen_at >= utcnow() - timedelta(seconds=5)


def test_bumped_session_is_readable_after_the_middleware_closes_its_db(tables: None) -> None:
    # AuthMiddleware resolves the session in its own DB session and closes it before the route
    # reads the row. The bump commits; without the expunge before it, that commit would expire
    # the row and /me would fail to load expires_at from a closed session (a 500).
    value = _age_session(last_seen_at=auth.LAST_SEEN_RESOLUTION + timedelta(seconds=1))
    with Session(get_engine()) as db:
        expires_at = db.exec(select(CoreSession)).one().expires_at
    client = TestClient(create_app(), base_url=BASE_URL, raise_server_exceptions=False)
    client.cookies.set(SESSION_COOKIE, value)
    response = client.get("/api/auth/me")
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["expiresAt"]) == expires_at
    with Session(get_engine()) as db:
        assert db.exec(select(CoreSession)).one().last_seen_at >= utcnow() - timedelta(seconds=5)


def test_session_revoked_while_bumping_last_seen_is_401_not_500(tables: None) -> None:
    # Another request (a logout, a registration) deletes the row between the lookup and the
    # last_seen_at bump.
    value = _age_session(last_seen_at=auth.LAST_SEEN_RESOLUTION + timedelta(seconds=1))
    deleted: list[str] = []

    def revoke(_conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("UPDATE core_session") and not deleted:
            deleted.append(statement)
            cursor.execute("DELETE FROM core_session")

    client = TestClient(create_app(), base_url=BASE_URL, raise_server_exceptions=False)
    client.cookies.set(SESSION_COOKIE, value)
    event.listen(get_engine(), "before_cursor_execute", revoke)
    try:
        status = client.get("/api/plugins").status_code
    finally:
        event.remove(get_engine(), "before_cursor_execute", revoke)
    assert deleted
    assert status == 401
    assert _session_rows() == 0


def test_delete_session(tables: None) -> None:
    with Session(get_engine()) as db:
        value = create_session(db)
        delete_session(db, value)
        assert resolve_session(db, value) is None
    assert _get_with_cookie(value) == 401


def test_cookie_flags() -> None:
    response = Response()
    set_session_cookie(response, "tok.sig")
    header = response.headers["set-cookie"]
    assert SESSION_COOKIE.startswith("__Host-")
    assert header.startswith(f"{SESSION_COOKIE}=tok.sig;")
    parts = {p.strip().lower() for p in header.split(";")}
    assert {"httponly", "secure", "samesite=lax", "path=/"} <= parts
    assert f"max-age={int(auth.SESSION_MAX_AGE.total_seconds())}" in parts
    assert not any(p.startswith("domain") for p in parts)


def test_csrf_header_required_on_unsafe_methods() -> None:
    client = auth_client(create_app())
    del client.headers["X-Lifeboard-CSRF"]
    assert client.get("/api/plugins").status_code == 200
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = client.request(method, "/api/anything")
        assert response.status_code == 403, method
    assert client.post("/api/anything", headers={"X-Lifeboard-CSRF": "1"}).status_code == 404


def test_expired_sessions_swept_on_create(tables: None) -> None:
    _age_session(expires_at=auth.SESSION_MAX_AGE + timedelta(seconds=1))
    _age_session(last_seen_at=auth.SESSION_IDLE + timedelta(seconds=1))
    with Session(get_engine()) as db:
        live = create_session(db)
    assert _session_rows() == 1
    assert _get_with_cookie(live) == 200


@pytest.mark.parametrize("value", ["0", "true", "yes", "", "1 ", "11"])
def test_csrf_header_must_be_exactly_1(value: str) -> None:
    client = auth_client(create_app())
    response = client.post("/api/anything", headers={"X-Lifeboard-CSRF": value})
    assert response.status_code == 403, value
    assert client.post("/api/anything", headers={"X-Lifeboard-CSRF": "1"}).status_code == 404


@pytest.mark.parametrize(
    "path",
    ["/api/healthx", "/api/health/x", "/api/health/", "/api/auth/logoutx", "/api/auth/login"],
)
def test_public_paths_match_exactly(path: str) -> None:
    client = anon_client(create_app())
    assert client.get(path).status_code == 401
    assert client.post(path, headers={"X-Lifeboard-CSRF": "1"}).status_code == 401


def test_session_constants() -> None:
    assert timedelta(days=30) == auth.SESSION_MAX_AGE
    assert timedelta(days=7) == auth.SESSION_IDLE
    response = Response()
    set_session_cookie(response, "tok.sig")
    assert "max-age=2592000" in response.headers["set-cookie"].lower()


def _freeze(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    monkeypatch.setattr(auth, "utcnow", lambda: now)


def test_absolute_expiry_boundary(tables: None, monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = utcnow()
    _freeze(monkeypatch, t0)
    with Session(get_engine()) as db:
        value = create_session(db)
        row = db.exec(select(CoreSession)).one()
        assert row.expires_at == t0 + timedelta(days=30)
        end = t0 + timedelta(days=30)
        row.last_seen_at = end - timedelta(minutes=1)  # never idle in this test
        db.add(row)
        db.commit()
        _freeze(monkeypatch, end - timedelta(microseconds=1))
        assert resolve_session(db, value) is not None
        _freeze(monkeypatch, end)
        assert resolve_session(db, value) is None


def test_idle_expiry_boundary(tables: None, monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = utcnow()
    _freeze(monkeypatch, t0)
    with Session(get_engine()) as db:
        alive, dead = create_session(db), create_session(db)
        _freeze(monkeypatch, t0 + timedelta(days=7) - timedelta(microseconds=1))
        assert resolve_session(db, alive) is not None
        _freeze(monkeypatch, t0 + timedelta(days=7))
        assert resolve_session(db, dead) is None


def test_root_path_does_not_bypass_auth() -> None:
    app = create_app([raw_routes_plugin()])
    anon = anon_client(app)
    client = TestClient(app, base_url=BASE_URL, root_path="/lb")
    assert client.get("/lb/api/health").status_code == 200
    assert client.get("/lb/api/plugins").status_code == 401
    assert client.get("/lb/docs").status_code == 401
    assert client.post("/lb/api/auth/logout").status_code == 403  # public, but no CSRF header
    client.cookies = auth_client(app).cookies
    assert client.get("/lb/api/plugins").status_code == 200
    assert client.post("/lb/api/raw/raw").status_code == 403
    assert client.post("/lb/api/raw/raw", headers={CSRF_HEADER: "1"}).text == "raw"
    with pytest.raises(WebSocketDisconnect), anon.websocket_connect("/api/raw/ws"):
        pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_uvicorn_root_path_does_not_bypass_auth(data_dir: Path, tables: None) -> None:
    port = _free_port()
    env = os.environ | {
        "DATA_DIR": str(data_dir),
        "SESSION_SECRET": TEST_SESSION_SECRET,
        "MCP_TOKEN": TEST_MCP_TOKEN,
    }
    args = ["-m", "uvicorn", "lifeboard.main:app", "--root-path", "/lb", "--port", str(port)]
    proc = subprocess.Popen(
        [sys.executable, *args],
        cwd=API_DIR,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(f"{base}/api/health", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            assert proc.poll() is None, "uvicorn exited"
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.1)
        # uvicorn prepends --root-path to the request path (it expects a proxy that strips the
        # prefix), so /api/plugins is what reaches the plugins route; /lb/api/... matches nothing.
        assert httpx.get(f"{base}/api/plugins").status_code == 401
        assert httpx.get(f"{base}/lb/api/plugins").status_code in (401, 404)
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.mark.parametrize("origin", ["https://evil.example", None, "https://localhost:444", ""])
def test_websocket_needs_the_site_origin(origin: str | None) -> None:
    client = auth_client(create_app([raw_routes_plugin()]))
    headers = {} if origin is None else {"Origin": origin}
    with (
        pytest.raises(WebSocketDisconnect) as e,
        client.websocket_connect("/api/raw/ws", headers=headers),
    ):
        pass
    assert e.value.code == 1008


@pytest.mark.parametrize(
    ("origins", "accepted"),
    [
        ([b"https://localhost"], True),
        ([b"https://localhost", b"https://evil.example"], False),
        ([b"https://evil.example", b"https://localhost"], False),
        ([b"https://localhost", b"https://localhost"], False),
    ],
)
def test_websocket_needs_exactly_one_origin(
    tables: None, origins: list[bytes], accepted: bool
) -> None:
    # Raw ASGI: TestClient folds repeated headers into one; real servers pass each one through.
    with Session(get_engine()) as db:
        cookie = f"{SESSION_COOKIE}={create_session(db)}".encode()
    reached: list[bool] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(True)

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    scope = {
        "type": "websocket",
        "path": "/api/raw/ws",
        "root_path": "",
        "headers": [(b"cookie", cookie)] + [(b"origin", o) for o in origins],
    }
    asyncio.run(auth.AuthMiddleware(inner)(scope, receive, send))
    assert bool(reached) is accepted
    assert sent == ([] if accepted else [{"type": "websocket.close", "code": 1008}])


def test_websocket_with_site_origin_and_session_is_accepted() -> None:
    assert get_settings().origin == "https://localhost"
    client = auth_client(create_app([raw_routes_plugin()]))
    with client.websocket_connect("/api/raw/ws", headers={"Origin": "https://localhost"}) as ws:
        assert ws.receive_text() == "hi"


def test_websocket_origin_uses_the_normalised_public_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PUBLIC_URL", "HTTPS://LifeBoard.Example.COM:443/app")
    get_settings.cache_clear()
    client = auth_client(create_app([raw_routes_plugin()]))
    origin = "https://lifeboard.example.com"
    with client.websocket_connect("/api/raw/ws", headers={"Origin": origin}) as ws:
        assert ws.receive_text() == "hi"


def test_last_seen_resolution_is_five_minutes(
    tables: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    t0 = utcnow()
    _freeze(monkeypatch, t0)
    with Session(get_engine()) as db:
        value = create_session(db)
        _freeze(monkeypatch, t0 + timedelta(minutes=4, seconds=59))
        row = resolve_session(db, value)
        assert row is not None and row.last_seen_at == t0
        _freeze(monkeypatch, t0 + timedelta(minutes=5))
        row = resolve_session(db, value)
        assert row is not None and row.last_seen_at == t0 + timedelta(minutes=5)
