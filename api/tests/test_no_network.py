import socket

import pytest


def test_name_resolution_is_refused() -> None:
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.gethostbyname("example.com")
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.gethostbyname_ex("example.com")
