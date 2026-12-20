"""The MCP server at /mcp: who gets in, what it serves, and that no plugin or body breaks it."""

import asyncio
import json
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError
from starlette.websockets import WebSocketDisconnect

from lifeboard.core import plugin_routes
from lifeboard.core.auth import SESSION_COOKIE
from lifeboard.core.json_body import ANON_MAX_BODY, MAX_JSON_BODY_BYTES
from lifeboard.core.plugin import (
    Ctx,
    EntriesPage,
    EntriesQuery,
    Entry,
    McpTool,
    Summary,
    ToolInputError,
)
from lifeboard.core.registry import PLUGINS, PluginRegistryError
from lifeboard.core.settings import get_settings
from lifeboard.main import create_app
from tests.clients import anon_client, auth_client, session_cookie
from tests.conftest import TEST_MCP_TOKEN, TEST_SESSION_SECRET
from tests.fakes import FakePlugin, serve_spa
from tests.mcp_client import (
    MCP_BASE_URL,
    bearer,
    call,
    error_text,
    mcp_client,
    rpc,
    serve,
    with_sdk_client,
)
from tests.test_no_5xx import TYPED_VALUES, VALUES

API_DIR = Path(__file__).resolve().parents[1]
T0 = datetime(2026, 1, 1, tzinfo=UTC)
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


class _Args(BaseModel):
    q: str = ""
    n: int = Field(1, le=1000)


class _Answer(BaseModel):
    n: float


class _Other(BaseModel):
    text: str


Handler = Callable[[Ctx, _Args], Awaitable[Any]]


async def _ok(ctx: Ctx, args: _Args) -> _Answer:
    return _Answer(n=args.n)


def _plugin(id: str = "aa", **handlers: Handler) -> FakePlugin:
    plugin = FakePlugin(id)
    plugin.tools = [
        McpTool(f"{id}_{name}", f"Does {name}.", _Args, _Answer, handler)
        for name, handler in (handlers or {"ok": _ok}).items()
    ]
    return plugin


@pytest.fixture
def migrated(data_dir: Path) -> None:
    """The real schema: Library searches a virtual table only its migration creates."""
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")


@pytest.fixture
def gate() -> Iterator[threading.Event]:
    """What a hung tool waits on; set in teardown so no thread outlives the test."""
    event = threading.Event()
    yield event
    event.set()


# Who gets in.

PATHS = ["/mcp", "/mcp/", "/MCP", "//mcp", "/mcp/x", "/mcp%2Fx"]
METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "BREW"]


def _bad_headers() -> dict[str, dict[str, str]]:
    cookie = {"Cookie": f"{SESSION_COOKIE}={session_cookie()}", "X-Lifeboard-CSRF": "1"}
    return {
        "nothing": {},
        "wrong token": bearer("wrong"),
        "session secret": bearer(TEST_SESSION_SECRET),
        "cookie only": cookie,
        "cookie and wrong token": {**cookie, **bearer("wrong")},
        "no scheme": {"Authorization": TEST_MCP_TOKEN},
        "basic": {"Authorization": f"Basic {TEST_MCP_TOKEN}"},
        "padded": {"Authorization": f"Bearer  {TEST_MCP_TOKEN}"},
    }


@pytest.mark.parametrize("path", PATHS)
def test_every_method_and_path_needs_the_token(tables: None, path: str) -> None:
    with TestClient(create_app(), base_url=MCP_BASE_URL) as client:
        for name, headers in _bad_headers().items():
            for method in METHODS:
                response = client.request(
                    method, f"{MCP_BASE_URL}{path}", headers=headers, content=b"["
                )
                assert response.status_code == 401, (name, method)
                assert response.headers["www-authenticate"] == "Bearer"
                assert response.headers["x-frame-options"] == "DENY"


def test_two_authorization_headers_are_refused(tables: None) -> None:
    with TestClient(create_app(), base_url=MCP_BASE_URL) as client:
        headers = [("Authorization", f"Bearer {t}") for t in (TEST_MCP_TOKEN, "wrong")]
        assert client.post("/mcp", headers=headers, json=LIST).status_code == 401


def test_an_anonymous_body_is_never_read() -> None:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("read the body")

    async def send(message: Any) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/mcp",
        "raw_path": b"/mcp",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"localhost"), (b"content-length", b"99999999")],
        "server": ("localhost", 443),
        "client": ("127.0.0.1", 5),
    }
    asyncio.run(create_app()(scope, receive, send))
    assert sent[0]["status"] == 401


def test_the_token_is_not_accepted_under_api() -> None:
    client = anon_client(create_app())
    for path in ("/api/plugins", "/api/summaries", "/api/mcp", "/docs", "/openapi.json"):
        assert client.get(path, headers=bearer()).status_code == 401, path


def test_websockets_are_closed() -> None:
    client = TestClient(create_app(), base_url=MCP_BASE_URL)
    for headers in ({}, bearer()):
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/mcp", headers=headers):
            pass


def test_only_post_to_the_exact_path_is_served() -> None:
    with mcp_client(create_app()) as client:
        assert client.post("/mcp", json=LIST).status_code == 200
        for method in ("GET", "DELETE", "PUT"):
            assert client.request(method, "/mcp").status_code == 405, method
        for path in ("/mcp/", "/MCP", "/mcp/x"):
            assert client.post(path, json=LIST).status_code == 404, path


def test_mcp_wins_over_the_spa_and_is_not_in_the_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spa = tmp_path / "spa"
    spa.mkdir()
    (spa / "index.html").write_text("<p>SPA</p>")
    serve_spa(monkeypatch, spa)
    app = create_app()
    with mcp_client(app) as client:
        html = {"Accept": "text/html"}
        assert "SPA" in client.get("/anything", headers=html).text  # control
        for path in ("/mcp", "/mcp/", "/mcp/x"):
            assert "SPA" not in client.get(path, headers=html).text
    assert not [p for p in app.openapi()["paths"] if "mcp" in p]


SITE = "board.example"


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Host": SITE}, 200),
        ({"Host": f"{SITE}:443"}, 200),
        ({"Host": "localhost:8000"}, 200),
        ({"Host": "127.0.0.1:8000"}, 200),
        ({"Host": "evil.example"}, 421),
        ({"Host": f"{SITE}.evil.example"}, 421),
        ({"Host": SITE, "Origin": f"https://{SITE}"}, 200),
        ({"Host": "localhost:8000", "Origin": "http://localhost:6274"}, 200),
        ({"Host": SITE, "Origin": "https://evil.example"}, 403),
        ({"Host": SITE, "Origin": "null"}, 403),
    ],
)
def test_host_and_origin(
    monkeypatch: pytest.MonkeyPatch, headers: dict[str, str], status: int
) -> None:
    monkeypatch.setenv("PUBLIC_URL", f"https://{SITE}")
    get_settings.cache_clear()
    with mcp_client(create_app()) as client:
        assert client.post("/mcp", json=LIST, headers=headers).status_code == status


# Bodies.

JSON = {"Content-Type": "application/json"}


def test_body_cap() -> None:
    with mcp_client(create_app()) as client:
        response = client.post("/mcp", content=b" " * (MAX_JSON_BODY_BYTES + 1), headers=JSON)
        assert response.status_code == 413
        padded = json.dumps(LIST).encode().ljust(MAX_JSON_BODY_BYTES)
        assert client.post("/mcp", content=padded, headers=JSON).status_code == 200


def _message(params: str, id: str = "1", method: str = '"tools/call"') -> str:
    return f'{{"jsonrpc":"2.0","id":{id},"method":{method},"params":{params}}}'


def _call(name: str, arguments: str) -> str:
    return _message(f'{{"name":{name},"arguments":{arguments}}}')


def _field(tool: str, field: str, more: str = "") -> Callable[[str], str]:
    return lambda v: _call(f'"{tool}"', f'{{{more}"{field}":{v}}}')


LIBRARY = '"plugin":"library",'
SHAPES: dict[str, Callable[[str], str]] = {
    "top": lambda v: v,
    "batch": lambda v: f"[{json.dumps(LIST)},{v}]",
    "id": lambda v: _message("{}", id=v, method='"tools/list"'),
    "method": lambda v: _message("{}", method=v),
    "params": _message,
    "name": lambda v: _call(v, "{}"),
    "arguments": lambda v: _call('"aa_ok"', v),
    "argument-name": lambda v: _call('"aa_ok"', f'{{"\\u0000":{v}}}'),
    "str-argument": _field("aa_ok", "q"),
    "int-argument": _field("aa_ok", "n"),
    "entries-plugin": _field("get_entries", "plugin"),
    "entries-q": _field("get_entries", "q", LIBRARY),
    "entries-start": _field("get_entries", "start", LIBRARY),
    "entries-limit": _field("get_entries", "limit", LIBRARY),
    "entries-cursor": _field("get_entries", "cursor", LIBRARY),
    "summary-end": _field("get_summary", "end"),
    "isbn": _field("library_check_owned", "isbn"),
    "title": _field("library_check_owned", "title"),
    "volume": _field("library_check_owned", "volume", '"title":"x",'),
    "series": _field("library_series_status", "series"),
}
# What the JSON check itself refuses; "big_int" is an integer it can still parse.
REFUSED = VALUES.keys() - {"big_int"}


@pytest.mark.parametrize("version", ["2025-06-18", "2026-07-28"])
@pytest.mark.parametrize("shape", SHAPES)
def test_no_hostile_body_gets_a_5xx(migrated: None, shape: str, version: str) -> None:
    """Nor an internal error or a failed tool: each one is the caller's mistake, or fine."""
    headers = JSON | {"MCP-Protocol-Version": version, "Mcp-Method": "tools/call"}
    with mcp_client(create_app([*PLUGINS, _plugin()])) as client:
        for name, value in TYPED_VALUES.items():
            body = SHAPES[shape](value).encode()
            response = client.post("/mcp", content=body, headers=headers)
            where = (name, response.status_code, response.text[:200])
            assert response.status_code < 500, where
            if name in REFUSED:
                assert response.status_code == 400, where
                assert response.json()["error"]["code"] == -32700, where
            assert "-32603" not in response.text, where
            assert "the server log" not in response.text, where


def test_a_large_body_is_checked_too() -> None:
    # Past ANON_MAX_BODY the check runs in the threadpool.
    body = json.dumps(LIST)[:-1] + ', "pad": "' + "x" * ANON_MAX_BODY + '", "n": 1e999}'
    with mcp_client(create_app()) as client:
        response = client.post("/mcp", content=body.encode(), headers=JSON)
    assert (response.status_code, response.json()["error"]["code"]) == (400, -32700)


def test_a_batch_is_refused() -> None:
    with mcp_client(create_app()) as client:
        for batch in ([], [LIST], [LIST, LIST]):
            response = client.post("/mcp", json=batch)
            assert response.status_code == 400
            assert response.json()["error"]["code"] == -32600


def test_other_bad_bodies() -> None:
    bodies = [b"", b"{not json", b"\xff\xfe", b'"x"', b"null", b"[" * 100_000]
    with mcp_client(create_app()) as client:
        for body in bodies:
            for kind in ("application/json", "text/plain", ""):
                response = client.post("/mcp", content=body, headers={"Content-Type": kind})
                assert response.status_code == 400, (body[:20], kind)


# What it serves.


def test_tools_are_listed_read_only_with_schemas() -> None:
    hello = {"name": "test", "version": "1"}
    start = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": hello}
    with mcp_client(create_app()) as client:
        tools = {t["name"]: t for t in rpc(client, "tools/list")["result"]["tools"]}
        capabilities = rpc(client, "initialize", start)["result"]["capabilities"]
    assert set(capabilities) == {"tools"}
    plugin_tools = {t.name for p in PLUGINS for t in p.tools}
    assert set(tools) == {"list_plugins", "get_summary", "get_entries"} | plugin_tools
    for tool in tools.values():
        assert tool["annotations"]["readOnlyHint"] is True
        assert tool["description"]
        assert tool["inputSchema"]["type"] == tool["outputSchema"]["type"] == "object"
        assert tool["inputSchema"]["additionalProperties"] is False
    assert tools["get_entries"]["inputSchema"]["required"] == ["plugin"]


@pytest.mark.parametrize(("id", "tool"), [("get", "summary"), ("list", "plugins")])
def test_a_plugin_tool_cannot_take_a_core_name(id: str, tool: str) -> None:
    with pytest.raises(PluginRegistryError, match=f"{id}_{tool}"):
        create_app([_plugin(id, **{tool: _ok})])


def test_list_plugins_and_get_summary_match_the_http_routes() -> None:
    app = create_app([*PLUGINS, FakePlugin("bad", fail=True)])
    http = auth_client(app)
    window = {"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00+09:00"}
    with mcp_client(app) as client:
        plugins = call(client, "list_plugins")["structuredContent"]["plugins"]
        assert plugins == http.get("/api/plugins").json()
        every = call(client, "get_summary", window)["structuredContent"]
        assert every == http.get("/api/summaries", params=window).json()
        assert every["results"]["bad"]["kind"] == "failed"
        one = call(client, "get_summary", {**window, "plugin": "library"})["structuredContent"]
        assert one == {**every, "results": {"library": every["results"]["library"]}}
        default = call(client, "get_summary")["structuredContent"]
        assert set(default["results"]) == {p["id"] for p in plugins}


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("get_summary", {"plugin": "nope"}, "unknown plugin 'nope'; use one of: aa"),
        ("get_summary", {"start": "yesterday"}, "start: "),
        ("get_summary", {"start": 5}, "start: "),
        ("get_summary", {"start": "2026-01-02T00:00", "end": "2026-01-01T00:00:00Z"}, "start: "),
        ("get_summary", {"start": "2026-01-02"}, "2026-01-31T09:00:00+09:00"),
        ("get_summary", {"end": " 2026-01-02 "}, "2026-01-31T09:00:00+09:00"),
        ("get_summary", {"end": "0001-01-01T00:00:00+14:00"}, "end: "),
        ("get_entries", {}, "plugin: "),
        ("get_entries", {"plugin": "nope"}, "unknown plugin 'nope'"),
        ("get_entries", {"plugin": "aa"}, "plugin 'aa' has no entries"),
        ("list_plugins", {"x": 1}, "unknown argument 'x'"),
        ("aa_ok", {"n": "many"}, "n: "),
        ("aa_ok", {"m": 1}, "unknown argument 'm'"),
    ],
)
def test_bad_arguments_are_tool_errors(tool: str, arguments: dict, message: str) -> None:
    with mcp_client(create_app([_plugin()])) as client:
        assert message in error_text(call(client, tool, arguments))


def test_an_unknown_tool_is_a_protocol_error() -> None:
    with mcp_client(create_app()) as client:
        error = rpc(client, "tools/call", {"name": "library_nope"})["error"]
        assert error == {"code": -32602, "message": "Unknown tool: library_nope"}


# Entries: the paging is the core's, the records are the plugin's.


class _Notes(FakePlugin):
    def __init__(self, *entries: Entry, more: bool = False) -> None:
        super().__init__("notes")
        self.page = EntriesPage(entries=list(entries), more=more)
        self.queries: list[EntriesQuery] = []

    async def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage:
        self.queries.append(query)
        return self.page


def _note(id: str, minute: int = 0, **data: Any) -> Entry:
    return Entry(id=id, title=id, timestamp=T0 + timedelta(minutes=minute), data=data)


def test_entries_query_and_cursor() -> None:
    plugin = _Notes(_note("b", 2), _note("a", 1), more=True)
    with mcp_client(create_app([plugin])) as client:
        page = call(client, "get_entries", {"plugin": "notes", "q": "  "})["structuredContent"]
        assert [e["id"] for e in page["entries"]] == ["b", "a"]
        plugin.page = EntriesPage(entries=[], more=False)
        arguments = {
            "plugin": "notes",
            "q": "x",
            "limit": 100,
            "start": "2026-01-01T00:00:00",
            "end": "2026-01-01T09:00:00+09:00",
            "cursor": page["next_cursor"],
        }
        last = call(client, "get_entries", arguments)["structuredContent"]
    assert last == {"entries": [], "next_cursor": None}
    default, query = plugin.queries
    assert default == EntriesQuery(limit=20)
    assert (query.q, query.limit, query.start, query.end) == ("x", 100, T0, T0)
    assert query.after is not None
    assert (query.after.timestamp, query.after.id) == (T0 + timedelta(minutes=1), "a")


@pytest.mark.parametrize(
    "arguments",
    [
        {"limit": 0},
        {"limit": 101},
        {"cursor": "nope"},
        {"cursor": "é"},
        {"cursor": ""},
        {"cursor": "e30"},
        {"start": "2026-01-02T00:00:00Z", "end": "2026-01-01T00:00:00Z"},
        {"start": "0001-01-01T00:00:00+14:00"},
        {"start": "2026-01-01", "end": "2026-01-01"},
        {"end": "2026-01-01"},
        {"q": "x" * 1001},
    ],
)
def test_entries_bad_arguments(arguments: dict[str, Any]) -> None:
    plugin = _Notes()
    with mcp_client(create_app([plugin])) as client:
        message = error_text(call(client, "get_entries", {"plugin": "notes", **arguments}))
    assert any(name in message for name in arguments), message
    assert plugin.queries == []


@pytest.mark.parametrize("entry", [_note("b", 1), _note("c", 1), _note("a", 2)])
def test_a_page_not_after_the_cursor_is_refused(entry: Entry) -> None:
    plugin = _Notes(_note("b", 1), more=True)
    with mcp_client(create_app([plugin])) as client:
        page = call(client, "get_entries", {"plugin": "notes"})["structuredContent"]
        after = {"plugin": "notes", "cursor": page["next_cursor"]}
        plugin.page = EntriesPage(entries=[entry], more=False)
        assert "the server log" in error_text(call(client, "get_entries", after))
        plugin.page = EntriesPage(entries=[_note("a", 1)], more=False)
        assert not call(client, "get_entries", after).get("isError")


@pytest.mark.parametrize(
    "page",
    [
        _Notes(_note("a", 1), _note("b", 2)),
        _Notes(_note("a"), _note("a")),
        _Notes(_note("c"), _note("b"), _note("a")),
        _Notes(more=True),
        _Notes(_note("a", x=float("nan"))),
        _Notes(_note("a", x="\ud800")),
        _Notes(_note("a", x=2**60)),
    ],
    ids=["oldest-first", "duplicate", "over-limit", "more-of-nothing", "nan", "surrogate", "big"],
)
def test_a_bad_page_is_an_error_not_a_wrong_answer(page: _Notes) -> None:
    with mcp_client(create_app([page])) as client:
        result = call(client, "get_entries", {"plugin": "notes", "limit": 2})
        assert "the server log" in error_text(result)


def test_entries_must_be_async() -> None:
    class Bad(FakePlugin):
        def entries(self, ctx: Ctx, query: EntriesQuery) -> EntriesPage: ...

    with pytest.raises(PluginRegistryError, match="'bad' entries must be an async def"):
        create_app([Bad("bad")])


# Tools that misbehave.


async def _write(ctx: Ctx, args: _Args) -> _Answer:
    ctx.session.execute(text("CREATE TABLE aa_x (n INTEGER)"))
    return _Answer(n=1)


async def _raise(ctx: Ctx, args: _Args) -> _Answer:
    raise ValueError(f"private detail {args.q}")


async def _exit(ctx: Ctx, args: _Args) -> _Answer:
    raise SystemExit(args.q)


async def _nan(ctx: Ctx, args: _Args) -> _Answer:
    return _Answer(n=float("nan"))


async def _wrong_type(ctx: Ctx, args: _Args) -> Any:
    return _Other(text="private detail")


async def _nothing(ctx: Ctx, args: _Args) -> Any:
    return None


async def _refuse(ctx: Ctx, args: _Args) -> _Answer:
    raise ToolInputError(f"cannot do {args.q}\ud800" + "x" * 1000)


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    """Everything logged, but for the test client's own lines."""
    return "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx"))


@pytest.mark.parametrize(
    ("handler", "outcome"),
    [
        (_write, "failed"),
        (_raise, "failed"),
        (_exit, "failed"),
        (_nan, "invalid"),
        (_wrong_type, "invalid"),
        (_nothing, "invalid"),
    ],
)
def test_a_broken_tool_gives_a_generic_error(
    caplog: pytest.LogCaptureFixture, handler: Handler, outcome: str
) -> None:
    caplog.set_level(logging.INFO)
    with mcp_client(create_app([_plugin(bad=handler, ok=_ok)])) as client:
        message = error_text(call(client, "aa_bad", {"q": "hunter2"}))
        assert call(client, "aa_ok")["structuredContent"] == {"n": 1}
    for internal in ("private", "hunter2", "Error", "aa_x", "Traceback"):
        assert internal not in message
    logged = _logged(caplog)
    assert f"outcome={outcome}" in logged
    assert "tool aa_bad" in logged and "Traceback" in logged  # the owner can find the cause
    assert "hunter2" not in logged


def test_a_tool_input_error_reaches_the_caller(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with mcp_client(create_app([_plugin(no=_refuse)])) as client:
        message = error_text(call(client, "aa_no", {"q": "hunter2"}))
    assert message.startswith("cannot do hunter2?xxx") and len(message) == 500
    assert "outcome=input_error" in _logged(caplog) and "hunter2" not in _logged(caplog)


def test_a_lone_surrogate_in_a_summary_is_invalid_data() -> None:
    async def surrogate(_: Any) -> Summary:
        return Summary(metrics={"x": "\ud800"})

    app = create_app([FakePlugin("aa", handler=surrogate)])
    with mcp_client(app) as client:
        result = call(client, "get_summary")["structuredContent"]["results"]["aa"]
    assert result["kind"] == "invalid"
    assert auth_client(app).get("/api/summaries").json()["results"]["aa"] == result


def test_a_hung_tool_times_out_and_the_cap_holds(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event, caplog: pytest.LogCaptureFixture
) -> None:
    cap = plugin_routes.MAX_TOOL_CALLS
    started: list[None] = []

    async def hang(ctx: Ctx, args: _Args) -> _Answer:
        started.append(None)
        gate.wait()
        return _Answer(n=1)

    caplog.set_level(logging.INFO)
    with mcp_client(create_app([_plugin("aa", hang=hang, ok=_ok)])) as client:
        monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.1)
        for _ in range(cap):
            assert "too long" in error_text(call(client, "aa_hang"))
        for tool in ("aa_hang", "aa_ok"):  # no slot is left for this plugin
            assert "busy" in error_text(call(client, tool))
        monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 30.0)
        # Its summary has slots of its own.
        summary = call(client, "get_summary")["structuredContent"]["results"]["aa"]
        assert summary["status"] == "ok"
        gate.set()
        assert call(client, "aa_ok")["structuredContent"] == {"n": 1}  # waits for a slot
    assert len(started) == cap
    outcomes = _logged(caplog)
    assert outcomes.count("outcome=timeout") == cap
    assert outcomes.count("outcome=busy") == 2


def test_a_hung_plugin_does_not_hold_up_another(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 30.0)
    running = threading.Semaphore(0)

    async def hang(ctx: Ctx, args: _Args) -> _Answer:
        running.release()
        gate.wait()
        return _Answer(n=1)

    with mcp_client(create_app([_plugin("aa", hang=hang), _plugin("bb")])) as client:
        threads = [
            threading.Thread(target=call, args=(client, "aa_hang"), daemon=True)
            for _ in range(plugin_routes.MAX_TOOL_CALLS)
        ]
        for thread in threads:
            thread.start()
        for _ in threads:
            assert running.acquire(timeout=20)
        assert call(client, "bb_ok")["structuredContent"] == {"n": 1}  # while aa's all hang
        gate.set()
        for thread in threads:
            thread.join(20)


def test_more_calls_than_slots_all_get_an_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """An agent may ask about a whole shelf at once."""
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 30.0)
    cap = plugin_routes.MAX_TOOL_CALLS
    meet = threading.Barrier(cap)

    async def together(ctx: Ctx, args: _Args) -> _Answer:
        meet.wait(20)  # passes only when that many run at once
        return _Answer(n=args.n)

    got: list[float] = []
    with mcp_client(create_app([_plugin(together=together)])) as client:

        def ask(n: int) -> None:
            got.append(call(client, "aa_together", {"n": n})["structuredContent"]["n"])

        threads = [threading.Thread(target=ask, args=(n,)) for n in range(cap * 3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(40)
    assert sorted(got) == list(range(cap * 3))


def test_a_query_past_the_deadline_is_interrupted(monkeypatch: pytest.MonkeyPatch) -> None:
    interrupted = threading.Event()
    endless = "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT max(n) FROM c"
    real_interrupt = plugin_routes.OpenConnections.interrupt
    querying = threading.Event()

    async def query(ctx: Ctx, args: _Args) -> _Answer:
        ctx.session.connection()
        querying.set()
        try:
            ctx.session.execute(text(endless))
        except DatabaseError:
            interrupted.set()
            raise
        return _Answer(n=1)

    def interrupt(self: plugin_routes.OpenConnections) -> None:
        # The deadline can pass just before the query starts, when there is nothing to abort.
        querying.wait(20)
        while not interrupted.wait(0.02):
            real_interrupt(self)

    with mcp_client(create_app([_plugin(query=query)])) as client:
        monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.3)
        monkeypatch.setattr(plugin_routes.OpenConnections, "interrupt", interrupt)
        assert "too long" in error_text(call(client, "aa_query"))
        assert interrupted.is_set()


def test_a_query_started_after_the_deadline_gives_its_slot_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing was running to interrupt at the deadline, so the next call has to do it."""
    endless = "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT max(n) FROM c"
    timed_out = threading.Event()

    async def late(ctx: Ctx, args: _Args) -> _Answer:
        ctx.session.connection()
        assert timed_out.wait(20)
        ctx.session.execute(text(endless))
        return _Answer(n=1)

    monkeypatch.setattr(plugin_routes, "MAX_TOOL_CALLS", 1)
    with mcp_client(create_app([_plugin(late=late, ok=_ok)])) as client:
        monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.5)
        assert "too long" in error_text(call(client, "aa_late"))
        [stuck] = plugin_routes._inflight["aa tools"].values()
        timed_out.set()
        try:
            # A call can come just before the query starts; a later one then frees the slot.
            assert any(not call(client, "aa_ok").get("isError") for _ in range(20))
        finally:
            while not stuck.future.done():
                stuck.connections.interrupt()
                time.sleep(0.02)


# Logging.


def test_every_call_is_logged_without_values(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with mcp_client(create_app([_plugin()])) as client:
        call(client, "aa_ok", {"q": "hunter2", "n": 5})
        call(client, "aa_ok", {"hunter2\nFAKE LINE": 1, "q": "hunter2"})
        call(client, "get_summary", {"plugin": "hunter2"})
        call(client, "list_plugins")
        rpc(client, "tools/call", {"name": "x\nFAKE LINE\x1b[31m" + "y" * 500})
    records = [r for r in caplog.records if r.getMessage().startswith("mcp call")]
    heads, tails = zip(*(r.getMessage().split(" ms=") for r in records), strict=True)
    assert heads == (
        "mcp call tool=aa_ok outcome=ok",
        "mcp call tool=aa_ok outcome=input_error",
        "mcp call tool=get_summary outcome=input_error",
        "mcp call tool=list_plugins outcome=ok",
        "mcp call tool=" + ("x?FAKE?LINE??31m" + "y" * 500)[:64] + " outcome=unknown_tool",
    )
    durations, names = zip(*(tail.split(" args=") for tail in tails), strict=True)
    assert names == ("n,q", "q,+1 unknown", "plugin", "-", "-")
    assert all(d.isdecimal() for d in durations)
    assert {(r.name, r.levelno) for r in records} == {("lifeboard.core.mcp_server", logging.INFO)}
    for private in ("hunter2", "FAKE LINE", TEST_MCP_TOKEN):
        assert private not in _logged(caplog)


# Lifecycle.


def test_the_app_starts_twice_in_one_process() -> None:
    app = create_app()
    for app_ in (app, app, create_app()):  # the SDK's session manager runs only once
        with mcp_client(app_) as client:
            assert client.post("/mcp", json=LIST).status_code == 200


def test_without_lifespan_it_is_unavailable_but_still_guarded(tables: None) -> None:
    client = TestClient(create_app(), base_url=MCP_BASE_URL)
    assert client.post("/mcp", json=LIST).status_code == 401
    assert client.post("/mcp", json=LIST, headers=bearer()).status_code == 503


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_the_sdk_client_accepts_every_result(mode: str) -> None:
    """It checks structured content against the published output schema."""
    notes = _Notes(_note("b", 2), _note("a", 1, n=1), more=True)
    calls: list[tuple[str, dict[str, Any], bool]] = [
        ("list_plugins", {}, False),
        ("get_summary", {}, False),
        ("get_entries", {"plugin": "notes"}, False),
        ("get_entries", {"plugin": "nope"}, True),
        ("aa_ok", {"n": 2}, False),
    ]

    async def use(client: Any) -> list[bool]:
        await client.list_tools()
        return [(await client.call_tool(name, args)).is_error for name, args, _ in calls]

    with serve(create_app([_plugin(), notes])) as url:
        assert with_sdk_client(url, use, mode) == [is_error for _, _, is_error in calls]
