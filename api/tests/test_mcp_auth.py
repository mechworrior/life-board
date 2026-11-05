from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from lifeboard.core.auth import SESSION_COOKIE, create_session
from lifeboard.core.db import get_engine
from lifeboard.core.mcp_auth import require_mcp_token
from lifeboard.core.settings import Settings, get_settings
from tests.conftest import TEST_MCP_TOKEN, TEST_SESSION_SECRET


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()

    @app.get("/mcp")
    def mcp(_: Annotated[None, Depends(require_mcp_token)]) -> dict[str, bool]:
        return {"ok": True}

    return TestClient(app, base_url="https://testserver")


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER", "bEaReR"])
def test_correct_token(client: TestClient, scheme: str) -> None:
    # RFC 7235: the auth scheme is case-insensitive.
    response = client.get("/mcp", headers={"Authorization": f"{scheme} {TEST_MCP_TOKEN}"})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Bearer wrong",
        f"Bearer {TEST_MCP_TOKEN}x",
        f"Bearer {TEST_SESSION_SECRET}",
        f"Basic {TEST_MCP_TOKEN}",
        TEST_MCP_TOKEN,
        "Bearer ",
        "Bearer é".encode("latin-1"),
        f"Bearer  {TEST_MCP_TOKEN}",
        f"Bearer {TEST_MCP_TOKEN} ",
        f"Bearer {TEST_MCP_TOKEN}\t",
        f"Bearer \t{TEST_MCP_TOKEN}",
    ],
)
def test_rejected(client: TestClient, header: str | bytes | None) -> None:
    headers = {} if header is None else {"Authorization": header}
    response = client.get("/mcp", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_session_cookie_alone_rejected(client: TestClient, tables: None) -> None:
    with Session(get_engine()) as db:
        client.cookies.set(SESSION_COOKIE, create_session(db))
    response = client.get("/mcp")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_empty_configured_token_rejects_empty_bearer() -> None:
    # Startup refuses an empty MCP_TOKEN; this guards the check itself if that is ever bypassed.
    app = FastAPI()

    @app.get("/mcp")
    def mcp(_: Annotated[None, Depends(require_mcp_token)]) -> dict[str, bool]:
        return {"ok": True}

    app.dependency_overrides[get_settings] = lambda: Settings(
        session_secret=TEST_SESSION_SECRET, mcp_token=""
    )
    client = TestClient(app, base_url="https://testserver")
    for header in ("Bearer ", "Bearer", "bearer  "):
        assert client.get("/mcp", headers={"Authorization": header}).status_code == 401, header
