import socket

import pytest


def test_name_resolution_is_refused() -> None:
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.gethostbyname("example.com")
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.gethostbyname_ex("example.com")


# Each layer on its own. The create_connection and selector sock_connect patches can't be
# pinned on Linux: both end in socket.connect, which its own guard covers.


def test_socket_connect_is_refused() -> None:
    with socket.socket() as s:
        s.settimeout(1)
        with pytest.raises(RuntimeError, match="must not use the network"):
            s.connect(("192.0.2.1", 80))


def test_socket_connect_ex_is_refused() -> None:
    with socket.socket() as s:
        s.settimeout(1)
        with pytest.raises(RuntimeError, match="must not use the network"):
            s.connect_ex(("192.0.2.1", 80))


def test_ipv4_mapped_ipv6_connect_is_refused() -> None:
    """`::ffff:192.0.2.1` is a remote IPv4 address, not a local one."""
    with socket.socket(socket.AF_INET6) as s:
        s.settimeout(1)
        with pytest.raises(RuntimeError, match="must not use the network"):
            s.connect(("::ffff:192.0.2.1", 80))


def test_getaddrinfo_is_refused() -> None:
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.getaddrinfo("example.com", 80)
