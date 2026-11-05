"""Browser sessions, default-deny /api protection (AuthMiddleware) and CSRF header check."""

import base64
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta

from fastapi import Request, Response
from sqlalchemy import delete, or_, update
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Session, col, select
from starlette._utils import get_route_path
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.requests import cookie_parser
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from lifeboard.core.api_http import is_api
from lifeboard.core.auth_models import CoreCredential, CoreSession, utcnow
from lifeboard.core.db import get_engine
from lifeboard.core.json_body import ANON_MAX_BODY, read_body, replay
from lifeboard.core.settings import ConfigError, get_settings, require_config, require_secrets

logger = logging.getLogger(__name__)

SESSION_COOKIE = "__Host-lifeboard_session"
SESSION_MAX_AGE = timedelta(days=30)  # absolute
SESSION_IDLE = timedelta(days=7)
LAST_SEEN_RESOLUTION = timedelta(minutes=5)

CSRF_HEADER = "X-Lifeboard-CSRF"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

SESSION_STATE_KEY = "lifeboard_session"
# Outside /api but still need a session, with or without a trailing slash (routing would
# redirect that to the bare path).
DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})

# Exact routing paths (root_path stripped) reachable without a session. Everything else under
# /api needs one.
PUBLIC_API_PATHS = frozenset(
    {
        "/api/health",
        "/api/auth/register/begin",
        "/api/auth/register/finish",
        "/api/auth/login/begin",
        "/api/auth/login/finish",
        "/api/auth/logout",
    }
)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _sign(token: str) -> str:
    key = get_settings().session_secret.encode()
    return b64url(hmac.new(key, token.encode(), hashlib.sha256).digest())


def _token_from_cookie(cookie: str | None) -> str | None:
    token, _, sig = (cookie or "").rpartition(".")
    if not token or not hmac.compare_digest(sig.encode(), _sign(token).encode()):
        return None
    return token


def _add_session(db: Session, credential_id: str | None) -> tuple[str, datetime]:
    """Add a new session to the open transaction, sweeping expired ones; return the signed
    cookie value and its expiry. The caller commits."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    db.exec(
        delete(CoreSession).where(
            or_(
                col(CoreSession.expires_at) <= now,
                col(CoreSession.last_seen_at) <= now - SESSION_IDLE,
            )
        )
    )
    expires_at = now + SESSION_MAX_AGE
    db.add(
        CoreSession(
            token_hash=hash_token(token),
            created_at=now,
            last_seen_at=now,
            expires_at=expires_at,
            credential_id=credential_id,
        )
    )
    return f"{token}.{_sign(token)}", expires_at


def create_session(db: Session, credential_id: str | None = None) -> str:
    """Store a new session, sweeping expired ones, and return the signed cookie value."""
    value, _ = _add_session(db, credential_id)
    db.commit()
    return value


def rotate_session(db: Session, old_cookie: str | None, credential_id: str) -> tuple[str, datetime]:
    """Replace the caller's session (if any) with one tied to credential_id, committing it with
    whatever the caller already changed in the open transaction."""
    old = _find(db, old_cookie)
    if old is not None:
        db.delete(old)
    value, expires_at = _add_session(db, credential_id)
    db.commit()
    return value, expires_at


def _find(db: Session, cookie: str | None) -> CoreSession | None:
    token = _token_from_cookie(cookie)
    if token is None:
        return None
    return db.exec(select(CoreSession).where(CoreSession.token_hash == hash_token(token))).first()


def _credential_exists(db: Session, credential_id: str) -> bool:
    query = select(CoreCredential.id).where(CoreCredential.credential_id == credential_id)
    return db.exec(query).first() is not None


def resolve_session(db: Session, cookie: str | None) -> CoreSession | None:
    row = _find(db, cookie)
    if row is None:
        return None
    now = utcnow()
    if (
        now >= row.expires_at
        or now - row.last_seen_at >= SESSION_IDLE
        or (row.credential_id is not None and not _credential_exists(db, row.credential_id))
    ):
        db.delete(row)
        db.commit()
        return None
    if now - row.last_seen_at >= LAST_SEEN_RESOLUTION:
        # Core UPDATE: a row deleted meanwhile (a logout, a registration) matches nothing,
        # where the ORM would raise StaleDataError. Detached first so the commit cannot expire it.
        db.expunge(row)
        bumped = db.exec(
            update(CoreSession).where(col(CoreSession.id) == row.id).values(last_seen_at=now)
        )
        db.commit()
        if bumped.rowcount != 1:
            return None
        set_committed_value(row, "last_seen_at", now)
    return row


def delete_session(db: Session, cookie: str | None) -> None:
    row = _find(db, cookie)
    if row is not None:
        db.delete(row)
        db.commit()


def set_session_cookie(response: Response, value: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        value,
        max_age=int(SESSION_MAX_AGE.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")


def current_session(request: Request) -> CoreSession | None:
    """The session AuthMiddleware resolved for this request, if any."""
    return request.scope.get("state", {}).get(SESSION_STATE_KEY)


def _resolve_in_thread(cookie: str | None) -> CoreSession | None:
    with Session(get_engine()) as db:
        return resolve_session(db, cookie)


class AuthMiddleware:
    """Default-deny for /api and the API docs, on the routing path (root_path stripped), before
    any routing.

    Covers every route type (plain Starlette routes, mounts, websockets), so a plugin cannot
    opt out by accident. Only exact PUBLIC_API_PATHS skip the session check; unsafe methods
    under /api always need the CSRF header, and websockets need the site's own Origin. An
    anonymous request that gets through (a public path) has its body capped at ANON_MAX_BODY.

    It also re-checks the startup config on the first request, so an app run without lifespan
    (uvicorn --lifespan off) fails closed instead of signing with an empty key. Not in
    create_app: the OpenAPI export imports the app without secrets.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.config_ok = False
        self.config_logged = False  # log a misconfiguration once, not on every request

    def _check_config(self) -> bool:
        if not self.config_ok:
            try:
                require_secrets(get_settings())
                require_config(get_settings())
            except ConfigError:
                if not self.config_logged:
                    self.config_logged = True
                    logger.exception("refusing to serve: invalid configuration")
                return False
            self.config_ok = True
        return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and not self._check_config():
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1011})
            else:
                await JSONResponse({"detail": "Server misconfigured"}, status_code=500)(
                    scope, receive, send
                )
            return
        # The path routing matches on: scope["path"] includes root_path in current Starlette.
        path = get_route_path(scope) if scope["type"] in ("http", "websocket") else ""
        if not (is_api(path) or path.rstrip("/") in DOCS_PATHS):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        # Exactly one Origin: a second one could hide behind whichever a proxy or framework reads.
        if scope["type"] == "websocket" and headers.getlist("origin") != [get_settings().origin]:
            await send({"type": "websocket.close", "code": 1008})  # cross-site websocket
            return
        cookie = cookie_parser(headers.get("cookie", "")).get(SESSION_COOKIE)
        session = await run_in_threadpool(_resolve_in_thread, cookie) if cookie else None
        scope.setdefault("state", {})[SESSION_STATE_KEY] = session

        if scope["type"] == "websocket":
            if session is None:
                await send({"type": "websocket.close", "code": 1008})
                return
        elif session is None and path not in PUBLIC_API_PATHS:
            response = JSONResponse({"detail": "Not authenticated"}, status_code=401)
            await response(scope, receive, send)
            return
        elif scope["method"] in UNSAFE_METHODS and is_api(path) and headers.get(CSRF_HEADER) != "1":
            response = JSONResponse({"detail": "Missing CSRF header"}, status_code=403)
            await response(scope, receive, send)
            return
        elif session is None:
            # Anonymous (so a public path): cap the body whatever its type, before anything
            # parses or even buffers much of it.
            body = await read_body(scope, receive, send, ANON_MAX_BODY)
            if body is None:
                return
            receive = replay(body, receive)
        await self.app(scope, receive, send)
