from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import lifeboard.main as main

BROWSER = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture(params=["spa", "no-spa"])
def client(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if request.param == "spa":
        static = tmp_path / "static"
        static.mkdir()
        (static / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
        monkeypatch.setattr(main, "STATIC_DIR", static)
    else:
        monkeypatch.setattr(main, "STATIC_DIR", tmp_path / "missing")
    return TestClient(main.create_app())


@pytest.mark.parametrize(
    "path", ["/api", "/api/", "/api/nope", "/api/dummy/nope", "/api/plugins/x"]
)
@pytest.mark.parametrize("headers", [BROWSER, {}, {"Accept": "*/*"}])
def test_unknown_api_path_is_json_404(client: TestClient, path: str, headers: dict) -> None:
    response = client.get(path, headers=headers)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize("path", ["/api/summaries", "/api/dummy/hello", "/api/plugins"])
def test_wrong_method_is_405(client: TestClient, path: str) -> None:
    for headers in (BROWSER, {}):
        response = client.post(path, headers=headers)
        assert response.status_code == 405, path
        assert "GET" in response.headers["allow"]


def test_wrong_method_on_unknown_path_is_404(client: TestClient) -> None:
    assert client.post("/api/nope").status_code == 404
    assert client.delete("/api/dummy/nope", headers=BROWSER).status_code == 404


@pytest.mark.parametrize(
    "path", ["/api/plugins", "/api/health", "/api/summaries", "/api/dummy/hello"]
)
def test_head_on_get_routes(client: TestClient, path: str) -> None:
    for headers in (BROWSER, {}):
        response = client.head(path, headers=headers)
        assert response.status_code == 200, path
        assert response.content == b""


def test_head_unknown_api_path_is_404(client: TestClient) -> None:
    response = client.head("/api/nope", headers=BROWSER)
    assert response.status_code == 404
    assert response.content == b""


def test_head_matches_get_headers(client: TestClient) -> None:
    get = client.get("/api/health")
    head = client.head("/api/health")
    assert head.headers["content-type"] == get.headers["content-type"]
    assert head.headers["content-length"] == get.headers["content-length"]


def test_non_api_prefix_paths_are_not_api(client: TestClient) -> None:
    response = client.get("/apiary", headers=BROWSER)
    if client.get("/", headers=BROWSER).status_code == 200:
        assert response.status_code == 200
        assert "<title>Life-Board</title>" in response.text
    else:
        assert response.status_code == 404
