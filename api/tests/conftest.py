import asyncio
import asyncio.base_events
import asyncio.proactor_events
import asyncio.selector_events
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
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)  # never a real one from the shell
    _clear_caches()
    plugin_routes.reset_inflight()
    yield tmp_path
    plugin_routes.reset_inflight()
    _clear_caches()


@pytest.fixture
def tables() -> None:
    create_tables()


def _is_local_host(host: Any) -> bool:
    if host in (None, "", "localhost"):
        return True
    try:
        ip = ipaddress.ip_address(str(host).split("%")[0])
    except ValueError:
        return False  # any other name would need DNS
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


def _is_local(sock: socket.socket, address: Any) -> bool:
    if sock.family == getattr(socket, "AF_UNIX", None):
        return True
    return _is_local_host(address[0] if isinstance(address, tuple) else address)


def _refuse(target: Any) -> None:
    raise RuntimeError(f"tests must not use the network: refused connect to {target!r}")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never leave the machine: only loopback and Unix sockets may connect.

    Guards socket connect/connect_ex, asyncio connects (Windows' Proactor loop bypasses
    socket.connect via ConnectEx) and non-loopback name resolution (getaddrinfo,
    gethostbyname, gethostbyname_ex). Not covered: UDP sendto, subprocesses, and C
    extensions that open their own sockets.

    Opt out: a test module overrides this with its own module-level fixture:

        @pytest.fixture(autouse=True)
        def no_network() -> None:
            pass
    """
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo
    real_gethostbyname, real_gethostbyname_ex = socket.gethostbyname, socket.gethostbyname_ex
    base, selector, proactor = (
        asyncio.base_events.BaseEventLoop,
        asyncio.selector_events.BaseSelectorEventLoop,
        asyncio.proactor_events.BaseProactorEventLoop,
    )
    real_create_connection = base.create_connection
    real_selector_connect, real_proactor_connect = selector.sock_connect, proactor.sock_connect

    def connect(self: socket.socket, address: Any) -> None:
        if not _is_local(self, address):
            _refuse(address)
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not _is_local(self, address):
            _refuse(address)
        return real_connect_ex(self, address)

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_local_host(host):
            _refuse(host)
        return real_getaddrinfo(host, *args, **kwargs)

    def gethostbyname(host: str) -> str:
        if not _is_local_host(host):
            _refuse(host)
        return real_gethostbyname(host)

    def gethostbyname_ex(host: str) -> Any:
        if not _is_local_host(host):
            _refuse(host)
        return real_gethostbyname_ex(host)

    async def create_connection(
        self: Any, protocol_factory: Any, host: Any = None, *a: Any, **kw: Any
    ) -> Any:
        if kw.get("sock") is None and not _is_local_host(host):
            _refuse(host)
        return await real_create_connection(self, protocol_factory, host, *a, **kw)

    def sock_connect_guard(real: Any) -> Any:
        async def sock_connect(self: Any, sock: socket.socket, address: Any) -> Any:
            if not _is_local(sock, address):
                _refuse(address)
            return await real(self, sock, address)

        return sock_connect

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "gethostbyname", gethostbyname)
    monkeypatch.setattr(socket, "gethostbyname_ex", gethostbyname_ex)
    monkeypatch.setattr(base, "create_connection", create_connection)
    monkeypatch.setattr(selector, "sock_connect", sock_connect_guard(real_selector_connect))
    monkeypatch.setattr(proactor, "sock_connect", sock_connect_guard(real_proactor_connect))
