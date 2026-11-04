from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE, create_session
from lifeboard.core.db import get_engine

BASE_URL = "https://testserver"  # Secure cookies need https


def anon_client(app: FastAPI) -> TestClient:
    SQLModel.metadata.create_all(get_engine())
    return TestClient(app, base_url=BASE_URL)


def auth_client(app: FastAPI) -> TestClient:
    client = anon_client(app)
    with Session(get_engine()) as db:
        client.cookies.set(SESSION_COOKIE, create_session(db))
    client.headers[CSRF_HEADER] = "1"
    return client
