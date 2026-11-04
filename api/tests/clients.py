import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE, AuthMiddleware, create_session
from lifeboard.core.db import get_engine

BASE_URL = "https://testserver"  # Secure cookies need https
# Tests build clients on several threads at once; create_all is not safe to race.
_SETUP_LOCK = threading.Lock()


def anon_client(app: FastAPI) -> TestClient:
    with _SETUP_LOCK:
        SQLModel.metadata.create_all(get_engine())
    return TestClient(app, base_url=BASE_URL)


def session_cookie() -> str:
    """A new signed session cookie value, stored in the current DATA_DIR (tables created)."""
    with _SETUP_LOCK, Session(get_engine()) as db:
        SQLModel.metadata.create_all(get_engine())
        return create_session(db)


def auth_headers() -> dict[str, str]:
    """Headers of a signed-in browser, for clients without a cookie jar (httpx, urllib)."""
    return {"Cookie": f"{SESSION_COOKIE}={session_cookie()}", CSRF_HEADER: "1"}


def auth_client(app: FastAPI) -> TestClient:
    client = anon_client(app)
    client.cookies.set(SESSION_COOKIE, session_cookie())
    client.headers[CSRF_HEADER] = "1"
    return client


def without_auth(app: FastAPI) -> FastAPI:
    """The app minus AuthMiddleware, for tests of what the middleware's own database lookup
    would hide (it opens a main-engine connection before the route runs)."""
    app.user_middleware = [m for m in app.user_middleware if m.cls is not AuthMiddleware]
    return app
