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
    "path",
    ["/api", "/api/", "/api/nope", "/api/dummy/nope", "/api/plugins/x"]
    + ["/API/nope", "/Api", "//api/nope", "///api", "//API/dummy/nope"],
)
@pytest.mark.parametrize("headers", [BROWSER, {}, {"Accept": "*/*"}])
def test_unknown_api_path_is_json_404(client: TestClient, path: str, headers: dict) -> None:
    # Absolute URL, or httpx reads "//api/nope" as host "api".
    response = client.get(f"http://testserver{path}", headers=headers)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize("path", ["/api/summaries", "/api/dummy/hello", "/api/plugins"])
def test_wrong_method_is_405(client: TestClient, path: str) -> None:
    for headers in (BROWSER, {}):
        response = client.post(path, headers=headers)
        assert response.status_code == 405, path
        allowed = {m.strip() for m in response.headers["allow"].split(",")}
        assert {"GET", "HEAD"} <= allowed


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


def test_trailing_slash_redirect_keeps_https_behind_proxy(client: TestClient) -> None:
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    # Caddy sets X-Forwarded-Proto; the entrypoint must let uvicorn trust it.
    entrypoint = (Path(__file__).parents[2] / "deploy/docker/entrypoint.sh").read_text()
    assert "--proxy-headers" in entrypoint
    assert "--forwarded-allow-ips='*'" in entrypoint

    proxied = TestClient(
        ProxyHeadersMiddleware(client.app, trusted_hosts="*"), follow_redirects=False
    )
    headers = {"Host": "board.example", "X-Forwarded-Proto": "https"}
    response = proxied.get("/api/plugins/", headers=headers)
    assert response.status_code == 307
    assert response.headers["location"] == "https://board.example/api/plugins"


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
