from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import lifeboard.main as main
from tests.clients import auth_client

BROWSER = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    (tmp_path / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
    monkeypatch.setattr(main, "STATIC_DIR", tmp_path)
    return auth_client(main.create_app())


def test_navigation_to_client_routes_gets_index(client: TestClient) -> None:
    for path in ("/", "/apps/dummy", "/settings"):
        response = client.get(path, headers=BROWSER)
        assert response.status_code == 200, path
        assert "<title>Life-Board</title>" in response.text


def test_api_routes_still_win(client: TestClient) -> None:
    assert client.get("/api/plugins", headers=BROWSER).json()[0]["id"] == "dummy"


@pytest.mark.parametrize("path", ["/api/nope", "/api/dummy/nope", "/api/plugins/nope"])
def test_unknown_api_path_is_json_404(client: TestClient, path: str) -> None:
    for headers in (BROWSER, {}):
        response = client.get(path, headers=headers)
        assert response.status_code == 404, path
        assert response.json() == {"detail": "Not Found"}
