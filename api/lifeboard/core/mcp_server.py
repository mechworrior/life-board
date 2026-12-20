"""The read-only MCP server at /mcp (ADR 0004, 0014, 0015, 0016).

McpMiddleware owns every path that could be taken for /mcp: it checks the token, then caps and
checks the body, and only then hands the request to the SDK. Tools come from the core (below)
and from each plugin's `tools`; both run on the summary engine in core/plugin_routes.py.
"""

import binascii
import json
import logging
import re
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from mcp_types import (
    INVALID_PARAMS,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    TextContent,
    Tool,
    ToolAnnotations,
)
from pydantic import BaseModel, BeforeValidator, Field, ValidationError
from starlette._utils import get_route_path
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from lifeboard.core.api_http import is_mcp
from lifeboard.core.json_body import (
    ANON_MAX_BODY,
    MAX_JSON_BODY_BYTES,
    InvalidJson,
    check_json,
    read_body,
    replay,
)
from lifeboard.core.mcp_auth import require_mcp_token
from lifeboard.core.plugin import (
    Ctx,
    EntriesPage,
    EntriesQuery,
    Entry,
    EntryPosition,
    HasEntries,
    McpTool,
    ServerPlugin,
    ToolInputError,
)
from lifeboard.core.plugin_routes import (
    CallFailed,
    PluginInfo,
    QueryDatetime,
    Summaries,
    list_infos,
    run_call,
    summarise,
    utc,
)
from lifeboard.core.registry import PluginRegistryError
from lifeboard.core.settings import Settings, get_settings

logger = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Read-only access to Tony's Life-Board: small personal apps called plugins. "
    "list_plugins names them, get_summary says what needs attention, get_entries reads records."
)
READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
PARSE_ERROR = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}

_FAILURES = {
    "failed": "The tool failed; the server log says why.",
    "invalid": "The tool returned invalid data; the server log says why.",
    "timeout": "The tool took too long and was stopped.",
    "busy": "The plugin is busy with earlier calls; try again later.",
}

Arguments = dict[str, Any]


# Arguments and results.


class NoArgs(BaseModel):
    pass


class PluginList(BaseModel):
    plugins: list[PluginInfo]


def _with_time(value: object) -> object:
    # A date alone would be read as midnight UTC, so start = end = today would find nothing.
    if isinstance(value, str) and ":" not in value:
        raise ValueError("give a date with a time and offset, like 2026-01-31T09:00:00+09:00")
    return value


Time = Annotated[QueryDatetime, BeforeValidator(_with_time)]
_TIME = (
    "An ISO 8601 date and time with an offset, like 2026-01-31T09:00:00+09:00; "
    "without an offset it is read as UTC."
)


class GetSummaryArgs(BaseModel):
    plugin: str | None = Field(None, description="A plugin id; leave out for every plugin.")
    start: Time = Field(None, description=f"{_TIME} Default: 24 hours before end.")
    end: Time = Field(None, description=f"{_TIME} Default: now.")


class GetEntriesArgs(BaseModel):
    plugin: str = Field(description="A plugin id.")
    q: str | None = Field(
        None,
        max_length=1000,
        description="One phrase to find inside a single field (for a book: title, reading, "
        "series, creator or notes). Not keywords: a title and an author together find nothing.",
    )
    start: Time = Field(None, description=f"Only entries added at or after this. {_TIME}")
    end: Time = Field(None, description=f"Only entries added at or before this. {_TIME}")
    limit: int = Field(20, ge=1, le=100, description="The most entries to return.")
    cursor: str | None = Field(None, description="next_cursor of the page before this one.")


class Entries(BaseModel):
    entries: list[Entry]
    next_cursor: str | None = Field(description="Null on the last page.")


def _parse[M: BaseModel](model: type[M], arguments: Arguments) -> M:
    """The arguments as model; ToolInputError says what is wrong with them."""
    try:
        return model.model_validate(arguments)
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False, include_input=False)
        raise ToolInputError(
            "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in errors[:5])
        ) from None


def _utc_arg(name: str, value: datetime | None) -> datetime | None:
    try:
        return utc(value) if value else None
    except OverflowError:
        raise ToolInputError(f"{name}: datetime is out of the supported range") from None


def _encode_cursor(position: EntryPosition) -> str:
    return urlsafe_b64encode(position.model_dump_json().encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> EntryPosition:
    try:
        raw = urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        position = EntryPosition.model_validate_json(raw)
        return EntryPosition(timestamp=utc(position.timestamp), id=position.id)
    except (ValueError, OverflowError, binascii.Error):
        raise ToolInputError("cursor: not a next_cursor this server gave out") from None


def _entries_query(args: GetEntriesArgs) -> EntriesQuery:
    start, end = _utc_arg("start", args.start), _utc_arg("end", args.end)
    if start and end and start > end:
        raise ToolInputError("start must not be after end")
    return EntriesQuery(
        q=args.q if args.q and args.q.strip() else None,
        start=start,
        end=end,
        after=None if args.cursor is None else _decode_cursor(args.cursor),
        limit=args.limit,
    )


def _entries_result(result: object, query: EntriesQuery) -> Entries:
    """The plugin's page with its cursor. A page that breaks the contract would make the next
    one skip or repeat records, so it is refused."""
    page = EntriesPage.model_validate(result)
    positions = [(utc(e.timestamp), e.id) for e in page.entries]
    if query.after:
        positions.insert(0, (query.after.timestamp, query.after.id))
    if len(page.entries) > query.limit or (page.more and not page.entries):
        raise ValueError("a page holds 1 to `limit` entries, or none when there are no more")
    if any(newer <= older for newer, older in zip(positions, positions[1:], strict=False)):
        raise ValueError("entries must be newest first by (timestamp, id), all after the cursor")
    last = EntryPosition(timestamp=positions[-1][0], id=positions[-1][1]) if page.more else None
    return Entries(entries=page.entries, next_cursor=_encode_cursor(last) if last else None)


# The tools.


@dataclass
class _Served:
    tool: Tool
    run: Callable[[Arguments], Awaitable[dict[str, Any]]]


def _serve(
    name: str,
    description: str,
    input_model: type[BaseModel],
    output_model: type[BaseModel],
    run: Callable[[Arguments], Awaitable[dict[str, Any]]],
) -> _Served:
    schema = input_model.model_json_schema()
    # A mistyped argument must not be dropped in silence: the answer would be to another question.
    schema.setdefault("additionalProperties", False)
    return _Served(
        Tool(
            name=name,
            description=description,
            input_schema=schema,
            # As results are dumped: without aliases (plugin_routes._plain).
            output_schema=output_model.model_json_schema(by_alias=False, mode="serialization"),
            annotations=READ_ONLY,
        ),
        run,
    )


def _plugin_tool(plugin: ServerPlugin, tool: McpTool) -> _Served:
    async def run(arguments: Arguments) -> dict[str, Any]:
        async def work(ctx: Ctx) -> object:
            return await tool.handler(ctx, _parse(tool.input_model, arguments))

        return await run_call(
            plugin.id, f"tool {tool.name}", work, tool.output_model, get_settings()
        )

    return _serve(tool.name, tool.description, tool.input_model, tool.output_model, run)


def _core_tools(plugins: Sequence[ServerPlugin]) -> list[_Served]:
    by_id = {p.id: p for p in plugins}

    def find(id: str) -> ServerPlugin:
        if id not in by_id:
            raise ToolInputError(f"unknown plugin {id[:40]!r}; use one of: {', '.join(by_id)}")
        return by_id[id]

    async def list_plugins(arguments: Arguments) -> dict[str, Any]:
        return PluginList(plugins=list_infos(plugins)).model_dump(mode="json")

    async def get_summary(arguments: Arguments) -> dict[str, Any]:
        args = _parse(GetSummaryArgs, arguments)
        chosen = plugins if args.plugin is None else [find(args.plugin)]
        try:
            result = await summarise(chosen, args.start, args.end, get_settings())
        except RequestValidationError as exc:
            [error] = exc.errors()
            raise ToolInputError(f"{error['loc'][-1]}: {error['msg']}") from None
        return result.model_dump(mode="json")

    async def get_entries(arguments: Arguments) -> dict[str, Any]:
        args = _parse(GetEntriesArgs, arguments)
        plugin = find(args.plugin)
        if not isinstance(plugin, HasEntries):
            raise ToolInputError(f"plugin {plugin.id!r} has no entries")
        query = _entries_query(args)

        async def work(ctx: Ctx) -> Entries:
            return _entries_result(await plugin.entries(ctx, query), query)

        return await run_call(plugin.id, "entries", work, Entries, get_settings())

    readable = ", ".join(p.id for p in plugins if isinstance(p, HasEntries)) or "none yet"
    return [
        _serve(
            "list_plugins",
            "List the Life-Board plugins: id, name and what each one holds.",
            NoArgs,
            PluginList,
            list_plugins,
        ),
        _serve(
            "get_summary",
            "Key numbers and the items that need attention now, per plugin. "
            "Answers 'what needs me today?'.",
            GetSummaryArgs,
            Summaries,
            get_summary,
        ),
        _serve(
            "get_entries",
            "Read a plugin's own records, newest first, optionally searched by text or time. "
            "An entry's timestamp is when it was added, not when it last changed. "
            f"Plugins with entries: {readable}.",
            GetEntriesArgs,
            Entries,
            get_entries,
        ),
    ]


def _loggable(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "?", name[:64])


class McpServer:
    """The tools of these plugins, served while run() is entered (once per app startup)."""

    def __init__(self, plugins: Sequence[ServerPlugin]) -> None:
        served = [*_core_tools(plugins), *(_plugin_tool(p, t) for p in plugins for t in p.tools)]
        self._tools: dict[str, _Served] = {}
        for item in served:
            if item.tool.name in self._tools:
                raise PluginRegistryError(f"tool name {item.tool.name!r} is already taken")
            self._tools[item.tool.name] = item
        self._server = Server(
            "life-board",
            version="1",
            instructions=INSTRUCTIONS,
            on_list_tools=self._list_tools,
            on_call_tool=self._call_tool,
        )
        self.manager: StreamableHTTPSessionManager | None = None

    @asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        # A new manager each time: the SDK's runs only once.
        manager = StreamableHTTPSessionManager(
            self._server,
            json_response=True,
            stateless=True,
            security_settings=_transport_security(get_settings()),
            max_request_body_size=MAX_JSON_BODY_BYTES,
        )
        async with manager.run():
            self.manager = manager
            try:
                yield
            finally:
                self.manager = None

    async def _list_tools(self, _ctx: Any, _params: Any) -> ListToolsResult:
        return ListToolsResult(tools=[item.tool for item in self._tools.values()])

    async def _call_tool(self, _ctx: Any, params: CallToolRequestParams) -> CallToolResult:
        """Run one tool. Logs its name, outcome, duration and the names of the arguments it
        knows: never a value, nor a name the caller made up."""
        started = time.monotonic()
        arguments = params.arguments or {}
        item = self._tools.get(params.name)
        known = item.tool.input_schema.get("properties", {}) if item else {}
        names = sorted(known.keys() & arguments.keys())
        if unknown := len(arguments) - len(names):
            names.append(f"+{unknown} unknown")
        outcome = "cancelled"
        try:
            if item is None:
                outcome = "unknown_tool"
                raise MCPError(INVALID_PARAMS, f"Unknown tool: {_loggable(params.name)}")
            outcome, result = await _run_tool(item, arguments)
            return result
        finally:
            logger.info(
                "mcp call tool=%s outcome=%s ms=%d args=%s",
                _loggable(params.name),
                outcome,
                (time.monotonic() - started) * 1000,
                ",".join(names) or "-",
            )


async def _run_tool(item: _Served, arguments: Arguments) -> tuple[str, CallToolResult]:
    """(outcome for the log, result). Never raises for a broken tool."""
    schema = item.tool.input_schema
    try:
        if schema["additionalProperties"] is False:
            known = schema.get("properties", {})
            for name in arguments:
                if name not in known:
                    takes = ", ".join(known) or "none"
                    raise ToolInputError(f"unknown argument {name[:40]!r}; it takes: {takes}")
        data = await item.run(arguments)
    except ToolInputError as exc:
        return "input_error", _error_result(str(exc))
    except CallFailed as exc:  # logged where it happened
        return exc.kind, _error_result(_FAILURES[exc.kind])
    except Exception:
        logger.exception("mcp tool %s failed", item.tool.name)
        return "failed", _error_result(_FAILURES["failed"])
    text = json.dumps(data, ensure_ascii=False)
    return "ok", CallToolResult(content=[TextContent(text=text)], structured_content=data)


def _error_result(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(text=message)], is_error=True)


# HTTP.


def _transport_security(settings: Settings) -> TransportSecuritySettings:
    """Only the site's own name, or this machine's. The token already stops a web page (DNS
    rebinding sends none); this is the second lock the MCP spec asks for."""
    local = ["localhost", "127.0.0.1", "[::1]"]
    hosts = [settings.rp_id, *local]
    return TransportSecuritySettings(
        allowed_hosts=[*hosts, *(f"{h}:*" for h in hosts)],
        allowed_origins=[settings.origin, *(f"http://{h}:*" for h in local)],
    )


class McpMiddleware:
    """Serves /mcp and refuses its look-alikes (is_mcp), before routing: so the SPA never
    answers there and the OpenAPI schema never lists it.

    Without exactly the bearer token every method and path gets 401 before its body is read. The
    body then gets the checks JSON under /api gets, whatever its Content-Type.
    """

    def __init__(self, app: ASGIApp, server: McpServer) -> None:
        self.app = app
        self.server = server

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = get_route_path(scope) if scope["type"] in ("http", "websocket") else ""
        if not is_mcp(path):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        # Exactly one header: a second could hide behind whichever a proxy reads.
        authorization = Headers(scope=scope).getlist("authorization")
        try:
            require_mcp_token(get_settings(), authorization[0] if len(authorization) == 1 else None)
        except HTTPException as exc:
            refused = JSONResponse({"detail": exc.detail}, exc.status_code, exc.headers)
            await refused(scope, receive, send)
            return
        if path != "/mcp":
            await JSONResponse({"detail": "Not Found"}, 404)(scope, receive, send)
            return
        if self.server.manager is None:  # e.g. uvicorn --lifespan off
            await JSONResponse({"detail": "MCP server not running"}, 503)(scope, receive, send)
            return
        body = await read_body(scope, receive, send, MAX_JSON_BODY_BYTES)
        if body is None:
            return
        if body:
            try:
                if len(body) > ANON_MAX_BODY:
                    await run_in_threadpool(check_json, body)
                else:
                    check_json(body)
            except InvalidJson:
                await JSONResponse(PARSE_ERROR, 400)(scope, receive, send)
                return
        await self.server.manager.handle_request(scope, replay(body, receive), send)
