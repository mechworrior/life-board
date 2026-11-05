from pathlib import Path

import httpx
import pytest

import lifeboard.main as main
from tests.clients import anon_client, auth_client
from tests.fakes import serve_spa

FRAMING = {"x-frame-options": "DENY", "content-security-policy": "frame-ancestors 'none'"}


@pytest.fixture(autouse=True)
def spa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    static = tmp_path / "static"  # tmp_path is DATA_DIR, which must not be served
    static.mkdir()
    (static / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
    serve_spa(monkeypatch, static)


def _framing(response: httpx.Response) -> dict[str, str | None]:
    return {k: response.headers.get(k) for k in FRAMING}


@pytest.mark.parametrize("path", ["/", "/settings", "/api/health", "/api/plugins", "/docs"])
def test_every_response_forbids_framing(path: str) -> None:
    response = auth_client(main.create_app()).get(path, headers={"Accept": "text/html"})
    assert response.status_code == 200, path
    assert _framing(response) == FRAMING


@pytest.mark.parametrize("path", ["/api/plugins", "/docs"])
def test_anonymous_401_forbids_framing(path: str) -> None:
    response = anon_client(main.create_app()).get(path)
    assert response.status_code == 401
    assert _framing(response) == FRAMING
