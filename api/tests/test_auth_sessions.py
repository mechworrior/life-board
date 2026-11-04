import base64
import hashlib
import hmac
import secrets
from datetime import timedelta

import pytest
from fastapi import FastAPI, Response
from fastapi.routing import APIRoute
from sqlmodel import Session, select

from lifeboard.core import auth
from lifeboard.core.auth import (
    PUBLIC_API_PATHS,
    SESSION_COOKIE,
    create_session,
    delete_session,
    resolve_session,
    set_session_cookie,
)
from lifeboard.core.auth_models import CoreSession, utcnow
from lifeboard.core.db import get_engine
from lifeboard.main import create_app
from tests.clients import anon_client, auth_client
from tests.conftest import TEST_SESSION_SECRET
from tests.fakes import FakePlugin


def _api_routes(app: FastAPI) -> list[tuple[str, set[str]]]:
    # FastAPI keeps included routers nested; walk their effective (prefixed) routes too.
    out = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            out.append((route.path, route.methods))
        elif hasattr(route, "effective_route_contexts"):
            out += [(c.path_format, c.methods) for c in route.effective_route_contexts()]
    return [(path, methods) for path, methods in out if path.startswith("/api")]


def _protected_requests(app: FastAPI) -> list[tuple[str, str]]:
    out = []
    for path, methods in _api_routes(app):
        if path in PUBLIC_API_PATHS:
            continue
        url = path.replace("{path:path}", "anything")
        out += [(method, url) for method in sorted(methods)]
    return out


@pytest.mark.parametrize("plugins", [None, [FakePlugin("x")]], ids=["registry", "fake"])
def test_every_non_public_api_route_requires_auth(plugins: list | None) -> None:
    app = create_app(plugins)
    requests = _protected_requests(app)
    urls = {url for _, url in requests}
    assert {"/api/plugins", "/api/summaries", "/api/auth/me", "/api/anything"} <= urls
    assert ("/api/dummy/hello" if plugins is None else "/api/x/ping") in urls
    client = anon_client(app)
    for method, url in requests:
        response = client.request(method, url)
        assert response.status_code == 401, (method, url)
        if method != "HEAD":
            assert response.json() == {"detail": "Not authenticated"}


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


def test_unknown_session_rejected(tables: None) -> None:
    token = secrets.token_urlsafe(32)
    assert _get_with_cookie(f"{token}.{_sign(token)}") == 401


def test_cookie_is_signed_with_session_secret(tables: None) -> None:
    with Session(get_engine()) as db:
        token, sig = create_session(db).split(".")
        assert sig == _sign(token)
        row = db.exec(select(CoreSession)).one()
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()


def _age_session(**changes: timedelta) -> str:
    with Session(get_engine()) as db:
        value = create_session(db)
        row = db.exec(select(CoreSession)).one()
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
