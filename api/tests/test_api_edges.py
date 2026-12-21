from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import lifeboard.main as main
from tests.clients import anon_client, auth_client, auth_headers
from tests.fakes import serve_spa

BROWSER = {"Accept": "text/html,application/xhtml+xml"}


def _app(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if request.param == "spa":
        static = tmp_path / "static"
        static.mkdir()
        (static / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
        serve_spa(monkeypatch, static)
    else:
        serve_spa(monkeypatch, None)
    return main.create_app()


@pytest.fixture(params=["spa", "no-spa"])
def client(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    return auth_client(_app(request, tmp_path, monkeypatch))


@pytest.mark.parametrize(
    "path",
    ["/api", "/api/", "/api/nope", "/api/library/nope", "/api/plugins/x"]
    + ["/API/nope", "/Api", "//api/nope", "///api", "//API/library/nope"],
)
@pytest.mark.parametrize("headers", [BROWSER, {}, {"Accept": "*/*"}])
def test_unknown_api_path_is_json_404(client: TestClient, path: str, headers: dict) -> None:
    # Absolute URL, or httpx reads "//api/nope" as host "api". https: the cookie is Secure.
    response = client.get(f"https://testserver{path}", headers=headers)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize("path", ["/api/summaries", "/api/library/collections", "/api/plugins"])
def test_wrong_method_is_405(client: TestClient, path: str) -> None:
    for headers in (BROWSER, {}):
        response = client.post(path, headers=headers)
        assert response.status_code == 405, path
        allowed = {m.strip() for m in response.headers["allow"].split(",")}
        assert {"GET", "HEAD"} <= allowed


def test_wrong_method_on_unknown_path_is_404(client: TestClient) -> None:
    assert client.post("/api/nope").status_code == 404
    assert client.delete("/api/library/nope", headers=BROWSER).status_code == 404


@pytest.mark.parametrize(
    "path", ["/api/plugins", "/api/health", "/api/summaries", "/api/library/collections"]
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


def test_trailing_slash_redirect_keeps_https_behind_proxy(client: TestClient) -> None:
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    # Caddy sets X-Forwarded-Proto; the entrypoint must let uvicorn trust it.
    entrypoint = (Path(__file__).parents[2] / "deploy/docker/entrypoint.sh").read_text()
    assert "--proxy-headers" in entrypoint
    assert "--forwarded-allow-ips='*'" in entrypoint

    proxied = TestClient(
        ProxyHeadersMiddleware(client.app, trusted_hosts="*"), follow_redirects=False
    )
    headers = {"Host": "board.example", "X-Forwarded-Proto": "https", **auth_headers()}
    response = proxied.get("/api/plugins/", headers=headers)
    assert response.status_code == 307
    assert response.headers["location"] == "https://board.example/api/plugins"


@pytest.fixture(params=["spa", "no-spa"])
def anon(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    return anon_client(_app(request, tmp_path, monkeypatch))


# AuthMiddleware wraps ApiHttpMiddleware: anonymous callers learn nothing about which /api
# routes or methods exist.


@pytest.mark.parametrize(
    "path",
    ["/api", "/api/", "/api/nope", "/api/library/nope", "/api/plugins/x"]
    + ["/API/plugins", "/API/nope", "/Api", "//api/plugins", "//api/nope", "///api"],
)
@pytest.mark.parametrize("headers", [BROWSER, {}])
def test_anonymous_unknown_api_path_is_401(anon: TestClient, path: str, headers: dict) -> None:
    response = anon.get(f"https://testserver{path}", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


@pytest.mark.parametrize("path", ["/api/summaries", "/api/library/collections", "/api/plugins"])
def test_anonymous_wrong_method_is_401(anon: TestClient, path: str) -> None:
    for method in ("POST", "PUT", "DELETE"):
        response = anon.request(method, path, headers={"X-Lifeboard-CSRF": "1"})
        assert response.status_code == 401, (method, path)
        assert "allow" not in response.headers


def test_anonymous_head_is_401(anon: TestClient) -> None:
    assert anon.head("/api/plugins").status_code == 401
    assert anon.head("/api/nope").status_code == 401


def test_authenticated_unknown_path_is_json_404(client: TestClient) -> None:
    response = client.get("/api/nope")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_authenticated_wrong_method_is_405(client: TestClient) -> None:
    response = client.put("/api/plugins")
    assert response.status_code == 405
    assert {"GET", "HEAD"} <= {m.strip() for m in response.headers["allow"].split(",")}


def test_auth_middleware_is_outermost() -> None:
    from lifeboard.core.api_http import ApiHttpMiddleware
    from lifeboard.core.auth import AuthMiddleware
    from lifeboard.core.framing import FramingMiddleware
    from lifeboard.core.json_body import JsonBodyMiddleware
    from lifeboard.core.mcp_server import McpMiddleware

    # Starlette runs user_middleware in list order: the first entry is the outermost.
    classes = [m.cls for m in main.create_app().user_middleware]
    assert classes == [
        FramingMiddleware,
        AuthMiddleware,
        McpMiddleware,  # passes on everything but /mcp, which has its own token
        JsonBodyMiddleware,
        ApiHttpMiddleware,
    ]


def test_head_on_streamed_get_ends_response_once() -> None:
    import asyncio

    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse

    from lifeboard.core.api_http import ApiHttpMiddleware

    app = FastAPI()

    @app.get("/api/stream")
    async def stream() -> StreamingResponse:
        return StreamingResponse(iter([b"a", b"b", b"c"]))

    sent: list[dict] = []

    received = False

    async def receive() -> dict:
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # never disconnects
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "HEAD",
        "path": "/api/stream",
        "raw_path": b"/api/stream",
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "http_version": "1.1",
        "scheme": "http",
        "server": ("test", 80),
        "client": ("test", 1),
    }
    asyncio.run(ApiHttpMiddleware(app)(scope, receive, send))
    bodies = [m for m in sent if m["type"] == "http.response.body"]
    assert [m.get("more_body", False) for m in bodies] == [False]
    assert all(m.get("body", b"") == b"" for m in bodies)


@pytest.mark.parametrize("spec_version", [None, "2.3", "2.4"])
def test_head_on_infinite_stream_ends_and_stops_generator(spec_version: str | None) -> None:
    import asyncio

    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse

    from lifeboard.core.api_http import ApiHttpMiddleware

    app = FastAPI()
    produced = 0

    async def forever():
        nonlocal produced
        while True:
            produced += 1
            yield b"x"
            await asyncio.sleep(0)

    @app.get("/api/stream")
    async def stream() -> StreamingResponse:
        return StreamingResponse(forever())

    sent: list[dict] = []
    received = False

    async def receive() -> dict:
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # never disconnects
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "HEAD",
        "path": "/api/stream",
        "raw_path": b"/api/stream",
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "http_version": "1.1",
        "scheme": "http",
        "server": ("test", 80),
        "client": ("test", 1),
    }
    if spec_version:
        scope["asgi"] = {"version": "3.0", "spec_version": spec_version}

    async def main() -> int:
        await asyncio.wait_for(ApiHttpMiddleware(app)(scope, receive, send), timeout=2)
        after = produced
        await asyncio.sleep(0.1)
        return after

    after = asyncio.run(main())
    assert produced == after  # the generator stopped with the response
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[1] == {"type": "http.response.body", "body": b"", "more_body": False}
