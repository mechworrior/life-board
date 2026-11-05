from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import lifeboard
import lifeboard.main as main
from lifeboard.core.settings import PACKAGED_STATIC_DIR, ConfigError, get_settings
from tests.clients import auth_client
from tests.fakes import serve_spa

BROWSER = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    (tmp_path / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
    serve_spa(monkeypatch, tmp_path)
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


def test_static_dir_serves_index_and_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = tmp_path / "per-run-build"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text("<title>per-run build</title>", encoding="utf-8")
    (build / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setenv("STATIC_DIR", str(build))
    get_settings.cache_clear()
    assert get_settings().static_dir == build.resolve()
    client = auth_client(main.create_app())
    assert "<title>per-run build</title>" in client.get("/", headers=BROWSER).text
    assert "<title>per-run build</title>" in client.get("/settings", headers=BROWSER).text
    assert client.get("/assets/app.js").text == "console.log(1)"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_default_static_dir_is_the_package_dir(
    value: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    if value is None:
        monkeypatch.delenv("STATIC_DIR", raising=False)
    else:
        monkeypatch.setenv("STATIC_DIR", value)
    get_settings.cache_clear()
    package = Path(lifeboard.__file__).resolve().parent / "static"
    assert get_settings().static_dir_override is None
    assert get_settings().static_dir == package == PACKAGED_STATIC_DIR


@pytest.mark.parametrize("make", [lambda d: None, lambda d: d.mkdir()])
def test_static_dir_without_index_is_refused(
    make: Callable[[Path], None], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Missing, or present without a build: a typo must not silently serve no SPA.
    build = tmp_path / "missing-build"
    make(build)
    monkeypatch.setenv("STATIC_DIR", str(build))
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="STATIC_DIR=.*has no index.html"):
        main.create_app()


def test_missing_packaged_dir_serves_no_spa(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_spa(monkeypatch, None)
    client = auth_client(main.create_app())
    assert client.get("/", headers=BROWSER).status_code == 404
    assert client.get("/api/health").json() == {"status": "ok"}
