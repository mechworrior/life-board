"""Calling /mcp in tests: raw JSON-RPC over a TestClient, or the SDK's client over real HTTP."""

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from lifeboard.core.settings import get_settings
from tests.clients import create_tables

# PUBLIC_URL is unset in tests, so the site is https://localhost.
MCP_BASE_URL = "https://localhost"


def bearer(token: str | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token or get_settings().mcp_token}"}


@contextmanager
def mcp_client(app: FastAPI) -> Iterator[TestClient]:
    """A client with the token, and the app's lifespan running (the MCP server needs it)."""
    create_tables()
    headers = {**bearer(), "Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url=MCP_BASE_URL, headers=headers) as client:
        yield client


def rpc(client: TestClient, method: str, params: Any = None) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    response = client.post("/mcp", json=body)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/json"  # not an event stream
    return response.json()


def call(client: TestClient, name: str, arguments: Any = None) -> dict[str, Any]:
    """The tool result; its text is checked to be the same JSON as the structured content."""
    result = rpc(client, "tools/call", {"name": name, "arguments": arguments or {}})["result"]
    if not result.get("isError"):
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result


def error_text(result: dict[str, Any]) -> str:
    assert result["isError"] is True
    assert "structuredContent" not in result
    return result["content"][0]["text"]


@contextmanager
def serve(app: FastAPI) -> Iterator[str]:
    """The app on a real uvicorn on a free loopback port; yields its base URL."""
    create_tables()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "uvicorn did not start"
        thread.join(0.02)
    try:
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


def with_sdk_client[T](url: str, use: Callable[[Client], Awaitable[T]], mode: str = "auto") -> T:
    """Run `use` with the SDK's own client connected to url/mcp with the token."""

    async def run() -> T:
        async with create_mcp_http_client(headers=bearer()) as http:
            transport = streamable_http_client(f"{url}/mcp", http_client=http)
            async with Client(transport, mode=mode) as client:
                return await use(client)

    return asyncio.run(run())
