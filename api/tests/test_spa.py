from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import lifeboard
import lifeboard.main as main
from lifeboard.core.settings import PACKAGED_STATIC_DIR, ConfigError, get_settings
from tests.clients import anon_client, auth_client
from tests.fakes import serve_spa

BROWSER = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    static = tmp_path / "static"  # tmp_path is DATA_DIR, which must not be served
    static.mkdir()
    (static / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
    serve_spa(monkeypatch, static)
    return auth_client(main.create_app())


def test_navigation_to_client_routes_gets_index(client: TestClient) -> None:
    for path in ("/", "/apps/library", "/settings"):
        response = client.get(path, headers=BROWSER)
        assert response.status_code == 200, path
        assert "<title>Life-Board</title>" in response.text


def test_api_routes_still_win(client: TestClient) -> None:
    assert client.get("/api/plugins", headers=BROWSER).json()[0]["id"] == "library"


@pytest.mark.parametrize("path", ["/api/nope", "/api/library/nope", "/api/plugins/nope"])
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


def _spa_in(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
    return folder


@pytest.mark.parametrize("relation", ["equal", "parent", "grandparent"])
def test_static_dir_exposing_data_dir_is_refused(
    relation: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "a" / "b"
    data.mkdir(parents=True)
    static = {"equal": data, "parent": data.parent, "grandparent": tmp_path}[relation]
    monkeypatch.setenv("DATA_DIR", str(data))
    serve_spa(monkeypatch, _spa_in(static))
    with pytest.raises(ConfigError, match="lifeboard.db would be served"):
        main.create_app()


def test_static_dir_exposing_data_dir_is_refused_whatever_the_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    data = tmp_path / "data"
    _spa_in(data)
    spelled = str(data / ".." / "data")
    if os.name == "nt":  # case-insensitive file system
        spelled = spelled.swapcase()
    monkeypatch.setenv("DATA_DIR", str(data))
    serve_spa(monkeypatch, Path(spelled))
    with pytest.raises(ConfigError, match="lifeboard.db would be served"):
        main.create_app()


def test_packaged_static_dir_exposing_data_dir_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lifeboard.core import settings as settings_module

    monkeypatch.delenv("STATIC_DIR", raising=False)
    monkeypatch.setattr(settings_module, "PACKAGED_STATIC_DIR", _spa_in(tmp_path / "pkg"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "pkg" / "data"))
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="lifeboard.db would be served"):
        main.create_app()


@pytest.mark.parametrize(
    "path",
    [
        "/lifeboard.db",
        "/../lifeboard.db",
        "/%2e%2e/lifeboard.db",
        "/..%2flifeboard.db",
        "/static/../lifeboard.db",
        "/%2e%2e%5clifeboard.db",
        "/..\\lifeboard.db",
    ],
)
def test_static_dir_inside_data_dir_never_serves_the_db(
    path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The E2E layout: the SPA in <DATA_DIR>/static, the database beside it.
    serve_spa(monkeypatch, _spa_in(tmp_path / "static"))
    client = anon_client(main.create_app())
    auth_client(client.app)  # creates lifeboard.db
    assert (tmp_path / "lifeboard.db").is_file()
    response = client.get(f"https://testserver{path}", headers=BROWSER)
    assert b"SQLite format" not in response.content
    assert response.status_code in (200, 404)
    if response.status_code == 200:  # the SPA fallback
        assert "<title>Life-Board</title>" in response.text


# ---- what browsers may keep ----


@pytest.fixture
def pwa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    static = _spa_in(tmp_path / "static")
    (static / "assets").mkdir()
    for name in ("sw.js", "manifest.webmanifest", "assets/app-1a2b.js"):
        (static / name).write_text("{}", encoding="utf-8")
    serve_spa(monkeypatch, static)
    return auth_client(main.create_app())


def test_hashed_assets_are_kept_and_everything_else_is_checked_again(pwa: TestClient) -> None:
    forever = "public, max-age=31536000, immutable"
    expected = {
        "/": "no-cache",
        "/apps/library": "no-cache",
        "/index.html": "no-cache",
        "/sw.js": "no-cache",
        "/manifest.webmanifest": "no-cache",
        "/assets/app-1a2b.js": forever,
        # Gone after an update: the 404 must not outlive it.
        "/assets/old-9f9f.js": "no-cache",
    }
    for path, cache in expected.items():
        response = pwa.get(path, headers=BROWSER if "." not in path else {})
        assert response.headers.get_list("cache-control") == [cache], path
    # A page in place of a missing asset must not be kept under the asset's name.
    page = pwa.get("/assets/old-9f9f.js", headers=BROWSER)
    if page.status_code == 200:
        assert page.headers["cache-control"] == "no-cache"


def test_worker_and_manifest_have_the_types_browsers_require(pwa: TestClient) -> None:
    assert pwa.get("/sw.js").headers["content-type"].startswith("text/javascript")
    manifest = pwa.get("/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")


def test_api_responses_are_not_given_an_asset_lifetime(pwa: TestClient) -> None:
    for path in ("/api/plugins", "/api/assets/app-1a2b.js"):
        assert "cache-control" not in pwa.get(path).headers, path
