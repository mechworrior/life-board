"""Browser sessions, default-deny /api protection and CSRF header check."""

import base64
import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from sqlmodel import Session, select

from lifeboard.core.auth_models import CoreSession, utcnow
from lifeboard.core.db import get_session
from lifeboard.core.settings import get_settings

SESSION_COOKIE = "__Host-lifeboard_session"
SESSION_MAX_AGE = timedelta(days=30)  # absolute
SESSION_IDLE = timedelta(days=7)
LAST_SEEN_RESOLUTION = timedelta(minutes=5)

CSRF_HEADER = "X-Lifeboard-CSRF"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Route templates reachable without a session. Everything else under /api needs one.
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


def create_session(db: Session) -> str:
    """Store a new session and return the signed cookie value."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    db.add(
        CoreSession(
            token_hash=hash_token(token),
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_MAX_AGE,
        )
    )
    db.commit()
    return f"{token}.{_sign(token)}"


def _find(db: Session, cookie: str | None) -> CoreSession | None:
    token = _token_from_cookie(cookie)
    if token is None:
        return None
    return db.exec(select(CoreSession).where(CoreSession.token_hash == hash_token(token))).first()


def resolve_session(db: Session, cookie: str | None) -> CoreSession | None:
    row = _find(db, cookie)
    if row is None:
        return None
    now = utcnow()
    if now >= row.expires_at or now - row.last_seen_at >= SESSION_IDLE:
        db.delete(row)
        db.commit()
        return None
    if now - row.last_seen_at >= LAST_SEEN_RESOLUTION:
        row.last_seen_at = now
        db.add(row)
        db.commit()
        db.refresh(row)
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


def current_session(
    request: Request, db: Annotated[Session, Depends(get_session)]
) -> CoreSession | None:
    return resolve_session(db, request.cookies.get(SESSION_COOKIE))


def _is_public(request: Request) -> bool:
    # scope["route"] is the original route, whose path omits include_router prefixes, so the
    # request path must also equal the template (public templates have no parameters).
    template = getattr(request.scope.get("route"), "path", None)
    return template in PUBLIC_API_PATHS and request.scope["path"] == template


def require_auth(
    request: Request, session: Annotated[CoreSession | None, Depends(current_session)]
) -> None:
    """App-level dependency: default-deny every /api route not in PUBLIC_API_PATHS."""
    if not request.scope["path"].startswith("/api/"):
        return
    if session is None and not _is_public(request):
        raise HTTPException(status_code=401, detail="Not authenticated")
    if request.method in UNSAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status_code=403, detail="Missing CSRF header")
