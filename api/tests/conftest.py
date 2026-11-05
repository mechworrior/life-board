import ipaddress
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import lifeboard.core.auth_models  # noqa: F401
from lifeboard.core import plugin_routes
from lifeboard.core.db import get_engine, get_summary_engine
from lifeboard.core.settings import get_settings
from tests.clients import create_tables

TEST_SESSION_SECRET = "session-secret-abcdefghijklmnopqrstuvwxyz"
TEST_MCP_TOKEN = "mcp-token-0123456789ZYXWVUTSRQPONMLKJ"


def _clear_caches() -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_summary_engine.cache_clear()


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_SECRET", TEST_SESSION_SECRET)
    monkeypatch.setenv("MCP_TOKEN", TEST_MCP_TOKEN)
    _clear_caches()
    plugin_routes.reset_inflight()
    yield tmp_path
    plugin_routes.reset_inflight()
    _clear_caches()


@pytest.fixture
def tables() -> None:
    create_tables()


def _is_local(sock: socket.socket, address: Any) -> bool:
    if sock.family == getattr(socket, "AF_UNIX", None):
        return True
    host = address[0] if isinstance(address, tuple) else address
    if host in ("localhost", ""):
        return True
    try:
        ip = ipaddress.ip_address(str(host).split("%")[0])
    except ValueError:
        return False  # connect() gets resolved IPs; any other name is unexpected
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never leave the machine: only loopback and Unix sockets may connect."""
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def refuse(address: Any) -> None:
        raise RuntimeError(f"tests must not use the network: refused connect to {address!r}")

    def connect(self: socket.socket, address: Any) -> None:
        if not _is_local(self, address):
            refuse(address)
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not _is_local(self, address):
            refuse(address)
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
