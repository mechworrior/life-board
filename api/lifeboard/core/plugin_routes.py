"""Shared routes that expose the plugin registry and summaries, and the engine that runs plugin
reads: summary() here, MCP tools and entries through run_call (core/mcp_server.py)."""

import asyncio
import concurrent.futures
import contextlib
import contextvars
import json
import logging
import math
import threading
import time
import traceback
from collections.abc import Awaitable, Callable, Hashable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, BeforeValidator, Field
from pydantic_core import to_jsonable_python
from sqlmodel import Session

from lifeboard.core.db import OpenConnections, get_summary_engine, summary_connections
from lifeboard.core.plugin import Ctx, DateRange, ServerPlugin, Summary, ToolInputError
from lifeboard.core.settings import Settings, get_settings

logger = logging.getLogger(__name__)

SUMMARY_TIMEOUT_S = 5.0
# Largest integer a JS number holds exactly (Number.MAX_SAFE_INTEGER).
MAX_SAFE_INT = 2**53 - 1

# (start, end) as requested; None is the default range.
_Key = tuple[datetime | None, datetime | None]


@dataclass
class _Call:
    """One plugin call; its future resolves to plain JSON data from the worker thread."""

    future: concurrent.futures.Future[dict[str, Any]]
    started: float  # time.monotonic()
    key: Hashable  # _Key for a summary; unique for a tool call, which is never shared
    pool: str  # in _inflight
    what: str = "summary"  # for the log
    timed_out: bool = False  # set under _inflight_lock by the first waiter that times out
    connections: OpenConnections = field(default_factory=OpenConnections)

    def deadline(self) -> float:
        return self.started + SUMMARY_TIMEOUT_S


# Calls one plugin may have in flight at once for ranges other than the default, each for a
# different range. The default range (what the dashboard asks for) always has its own slot.
MAX_CALLS_PER_PLUGIN = 2
DEFAULT_RANGE: _Key = (None, None)

# Tool and entries calls one plugin may have in flight at once.
MAX_TOOL_CALLS = 4

# Pool (plugin id for summaries, "<plugin id> tools" for the rest) -> key -> the running call.
_inflight: dict[str, dict[Hashable, _Call]] = {}
_inflight_lock = threading.Lock()


def reset_inflight() -> None:
    with _inflight_lock:
        _inflight.clear()


def utc(value: datetime) -> datetime:
    # Naive values are treated as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _range_error(loc: str, msg: str, value: str) -> RequestValidationError:
    return RequestValidationError(
        [{"type": "value_error", "loc": ("query", loc), "msg": msg, "input": value}]
    )


class PluginFailed(Exception):
    """The plugin raised; BaseExceptions (SystemExit, CancelledError, ...) end up here too."""


class PluginInvalid(Exception):
    """The plugin returned something that is not its finite, JSON-safe result model."""


def _safe_int(text: str) -> int:
    value = int(text)
    if abs(value) > MAX_SAFE_INT:
        raise ValueError("integer too large for a JS number")
    return value


def _decimal(value: Decimal) -> int | float:
    # Pydantic would send a Decimal (from Numeric columns and SUM) as a string, "NaN" included.
    if not value.is_finite():
        raise ValueError("non-finite Decimal")
    # Checked before int(): 1e999999 would be a huge int. Past 2^53 a float loses digits too.
    if value.copy_abs() > MAX_SAFE_INT:  # abs() can raise Overflow
        raise ValueError("Decimal too large for a JS number")
    if value == value.to_integral_value():
        return int(value)
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Decimal too large for a float")
    return number


def _jsonable(value: object) -> object:
    # Pydantic would send a naive datetime without an offset.
    if isinstance(value, Decimal):
        return _decimal(value)
    if isinstance(value, datetime):
        value = utc(value)
    return to_jsonable_python(value)


def _plain(value: object, model: type[BaseModel]) -> dict[str, Any]:
    """Validate and round-trip through JSON, so only plain data leaves the worker."""
    try:
        dumped = model.model_validate(value).model_dump()
        # Python-mode dump: the JSON mode would turn NaN/inf into null instead of failing.
        text = json.dumps(dumped, allow_nan=False, default=_jsonable, ensure_ascii=False)
        # encode() refuses a lone surrogate, which no response could carry.
        return json.loads(text.encode(), parse_int=_safe_int)
    except BaseException as exc:
        raise PluginInvalid(type(exc).__name__) from exc


def _run(
    work: Callable[[Ctx], Awaitable[object]], model: type[BaseModel], settings: Settings
) -> dict[str, Any]:
    # Worker thread: own event loop and own read-only session per call.
    try:
        session = Session(get_summary_engine())
        try:
            result = asyncio.run(work(Ctx(session=session, settings=settings)))
            # Before the rollback expires any ORM objects the result holds.
            return _plain(result, model)
        finally:
            session.rollback()
            session.close()
    except PluginInvalid:
        raise
    except BaseException as exc:
        raise PluginFailed(type(exc).__name__) from exc


_MESSAGE_LIMIT = 200
_INT_LIMIT = 10**50
_REFUSAL_LIMIT = 500


def _message(exc: BaseException) -> str:
    """exc's message when building it runs no plugin code, else ""."""
    cls = type(exc)
    if cls.args is not BaseException.args:
        return ""
    builtin = next((b for b in (BaseException, KeyError) if cls.__str__ is b.__str__), None)
    if builtin is None:
        return ""
    args: list[object] = []
    for arg in exc.args:
        if type(arg) is str:
            args.append(arg[:_MESSAGE_LIMIT])
        elif type(arg) is float or (type(arg) is int and abs(arg) < _INT_LIMIT):
            args.append(arg)
        else:
            return ""
    return str(builtin(*args))[:_MESSAGE_LIMIT]


def _describe(exc: BaseException | None, messages: bool = True) -> str:
    """Type names, safe messages (unless messages is off) and frames of exc and what caused it.

    No other str() or repr(): a plugin's exception (or a ValidationError quoting its value)
    can hang there, and logging would hang holding the handler lock the event loop logs through.
    """
    parts: list[str] = []
    seen: set[int] = set()
    link = ""
    while exc is not None and len(parts) < 5 and id(exc) not in seen:
        seen.add(id(exc))
        name = f"{type(exc).__module__}.{type(exc).__qualname__}"
        message = _message(exc) if messages else ""
        frames = traceback.format_list(traceback.extract_tb(exc.__traceback__))
        parts.append(f"{link}{name}{': ' + message if message else ''}\n{''.join(frames)}")
        if exc.__cause__ is not None:
            exc, link = exc.__cause__, "caused by "
        elif not exc.__suppress_context__:
            exc, link = exc.__context__, "while handling "
        else:
            exc = None
    return "".join(parts)


def _refusal(error: Exception | None) -> ToolInputError | None:
    """A fresh copy, safe to send, of the ToolInputError the plugin raised, if it did."""
    cause = error.__cause__ if error is not None else None
    if not isinstance(cause, ToolInputError):
        return None
    message = cause.args[0] if cause.args and type(cause.args[0]) is str else "Invalid arguments"
    return ToolInputError(message[:_REFUSAL_LIMIT].encode(errors="replace").decode())


def _finish(plugin_id: str, call: _Call, result: dict[str, Any] | None, error: Exception | None):
    # Clear before settling, so the next request starts a new call.
    with _inflight_lock:
        calls = _inflight.get(call.pool, {})
        if calls.get(call.key) is call:
            del calls[call.key]
            if not calls:
                del _inflight[call.pool]
    is_tool = call.pool != plugin_id
    if is_tool and (refusal := _refusal(error)) is not None:
        with contextlib.suppress(concurrent.futures.InvalidStateError):
            call.future.set_exception(refusal)
        return
    detail = ""
    if error is not None:
        cause = error.__cause__
        # A tool's exception message can quote the caller's arguments, which are never logged.
        detail = _describe(cause, messages=not is_tool) if cause is not None else ""
        # Waiters get a bare copy: nothing the plugin made reaches the event loop.
        error = type(error)(type(cause).__qualname__ if cause is not None else "")
    # Settle before logging, so a slow log never delays the response.
    with contextlib.suppress(concurrent.futures.InvalidStateError):
        if error is None:
            call.future.set_result(result)
        else:
            call.future.set_exception(error)
    if error is not None:
        late = call.timed_out or time.monotonic() > call.deadline()
        what = "returned invalid data" if isinstance(error, PluginInvalid) else "failed"
        logger.log(
            logging.WARNING if late else logging.ERROR,
            "%s %s for plugin %s%s: %s\nTraceback (frames only):\n%s",
            call.what,
            what,
            plugin_id,
            " after its deadline" if late else "",
            error.args[0],
            detail,
        )


def _launch(plugin_id: str, call: _Call, run: Callable[[], dict[str, Any]]) -> None:
    """Run it on a daemon thread of its own and settle call with the outcome."""

    def worker() -> None:
        summary_connections.set(call.connections)
        try:
            _finish(plugin_id, call, run(), None)
        except Exception as exc:  # PluginFailed or PluginInvalid
            _finish(plugin_id, call, None, exc)

    context = contextvars.copy_context()
    thread = threading.Thread(
        target=context.run, args=(worker,), name=f"{call.what}-{plugin_id}", daemon=True
    )
    try:
        thread.start()
    except Exception as exc:
        failed = PluginFailed(type(exc).__name__)
        failed.__cause__ = exc
        _finish(plugin_id, call, None, failed)


def _acquire(
    plugin: ServerPlugin, key: _Key, window: DateRange, settings: Settings
) -> tuple[_Call | None, bool, list[concurrent.futures.Future[dict[str, Any]]]]:
    """The in-flight call for this range, or a new one on a daemon thread (True if new).

    None when the plugin already has MAX_CALLS_PER_PLUGIN calls in flight for other
    non-default ranges; the list then holds their futures, to wait for a slot.
    """
    with _inflight_lock:
        calls = _inflight.get(plugin.id, {})
        call = calls.get(key)
        if call is not None:
            return call, False, []
        others = [c.future for k, c in calls.items() if k != DEFAULT_RANGE]
        if key != DEFAULT_RANGE and len(others) >= MAX_CALLS_PER_PLUGIN:
            return None, False, others
        call = _Call(concurrent.futures.Future(), time.monotonic(), key, plugin.id)
        _inflight.setdefault(plugin.id, {})[key] = call

    _launch(
        plugin.id, call, lambda: _run(lambda ctx: plugin.summary(ctx, window), Summary, settings)
    )
    return call, True, []


def _wrap(future: concurrent.futures.Future[dict[str, Any]]) -> asyncio.Future[dict[str, Any]]:
    wrapped = asyncio.wrap_future(future)
    # Retrieve a result nobody awaits any more (a waiter timed out), or asyncio logs
    # "Future exception was never retrieved".
    wrapped.add_done_callback(lambda f: f.cancelled() or f.exception())
    return wrapped


class PluginInfo(BaseModel):
    id: str
    name: str
    description: str


class SummaryOk(BaseModel):
    status: Literal["ok"]
    summary: Summary


class SummaryError(BaseModel):
    status: Literal["error"]
    kind: Literal["failed", "timeout", "invalid", "busy"]
    error: str


SummaryResult = Annotated[SummaryOk | SummaryError, Field(discriminator="status")]


class Summaries(BaseModel):
    range: DateRange
    results: dict[str, SummaryResult]


_ERRORS = {
    "failed": "Summary failed",
    "timeout": "Summary timed out",
    "invalid": "Summary returned invalid data",
    "busy": "Summary still running",
}


Kind = Literal["failed", "timeout", "invalid", "busy"]


def _error(kind: Kind) -> SummaryError:
    return SummaryError(status="error", kind=kind, error=_ERRORS[kind])


class CallFailed(Exception):
    """A plugin call gave no result; already logged."""

    def __init__(self, kind: Kind) -> None:
        super().__init__(kind)
        self.kind: Kind = kind


async def _wait_for_slot(
    others: Sequence[concurrent.futures.Future[dict[str, Any]]],
    give_up: float,
    what: str,
    plugin_id: str,
) -> None:
    """Return once one of the calls holding the slots ends; CallFailed("busy") after give_up."""
    remaining = give_up - time.monotonic()
    if remaining <= 0:
        logger.warning("%s still running for plugin %s", what, plugin_id)
        raise CallFailed("busy")
    await asyncio.wait(
        [_wrap(f) for f in others], timeout=remaining, return_when=asyncio.FIRST_COMPLETED
    )


async def _join(plugin_id: str, call: _Call, started: bool) -> dict[str, Any]:
    """The call's result, waiting until its deadline. Raises CallFailed, or the ToolInputError
    the plugin raised."""
    # Log lines here carry only plain strings: the loop must never wait on plugin code.
    done = call.future.done()
    if not (started or done) and time.monotonic() >= call.deadline():
        call.connections.interrupt()  # again, in case it started another query since
        logger.warning("%s still running for plugin %s", call.what, plugin_id)
        raise CallFailed("busy")
    # Join the running call; shield it so one waiter's timeout or disconnect cancels
    # only that waiter. wrap_future also bridges a call started on another event loop.
    waiter = asyncio.shield(_wrap(call.future))
    try:
        remaining = call.deadline() - time.monotonic()
        return await asyncio.wait_for(waiter, None if done else remaining)
    except TimeoutError:
        with _inflight_lock:
            first, call.timed_out = not call.timed_out, True
        if first:  # once per call, not per waiter
            # End its queries: a reader left running pins the WAL, which then keeps growing.
            call.connections.interrupt()
            logger.warning("%s timed out for plugin %s", call.what, plugin_id)
        raise CallFailed("timeout") from None
    except ToolInputError:
        raise
    except Exception as exc:  # already logged by the worker
        raise CallFailed("invalid" if isinstance(exc, PluginInvalid) else "failed") from None


async def run_call(
    plugin_id: str,
    what: str,
    work: Callable[[Ctx], Awaitable[object]],
    model: type[BaseModel],
    settings: Settings,
) -> dict[str, Any]:
    """Run one MCP read the way summary() runs (own daemon thread, write-refusing session,
    deadline, result checked against model) and return plain JSON data.

    At most MAX_TOOL_CALLS run at once per plugin; the next waits for a slot up to its own
    deadline. Raises ToolInputError (from work, safe to show) or CallFailed (already logged).
    """
    pool = f"{plugin_id} tools"
    give_up = time.monotonic() + SUMMARY_TIMEOUT_S
    while True:
        with _inflight_lock:
            running = list(_inflight.get(pool, {}).values())
            if len(running) < MAX_TOOL_CALLS:
                call = _Call(concurrent.futures.Future(), time.monotonic(), object(), pool, what)
                _inflight.setdefault(pool, {})[call.key] = call
                break
        for overdue in running:  # again, in case it started another query since its deadline
            if time.monotonic() >= overdue.deadline():
                overdue.connections.interrupt()
        await _wait_for_slot([c.future for c in running], give_up, "tool calls", plugin_id)
    _launch(plugin_id, call, lambda: _run(work, model, settings))
    return await _join(plugin_id, call, True)


async def _summarise(
    plugin: ServerPlugin, key: _Key, window: DateRange, settings: Settings
) -> SummaryOk | SummaryError:
    give_up = time.monotonic() + SUMMARY_TIMEOUT_S
    try:
        while True:
            call, started, others = _acquire(plugin, key, window, settings)
            if call is not None:
                break
            # Over the cap: wait for one of the other ranges' calls to end.
            await _wait_for_slot(others, give_up, "summaries of other ranges", plugin.id)
        data = await _join(plugin.id, call, started)
    except CallFailed as exc:
        return _error(exc.kind)
    try:
        return SummaryOk.model_validate({"status": "ok", "summary": data})
    except Exception:
        logger.exception("summary returned invalid data for plugin %s", plugin.id)
        return _error("invalid")


def _iso_only(value: object) -> object:
    # Pydantic would read a bare number as a Unix timestamp.
    try:
        float(str(value))
    except ValueError:
        return value
    raise ValueError("expected an ISO-8601 datetime, not a number")


QueryDatetime = Annotated[datetime | None, BeforeValidator(_iso_only)]


def _window(start: datetime | None, end: datetime | None) -> DateRange:
    out_of_range = "datetime is out of the supported range"
    try:
        end_utc = utc(end) if end else datetime.now(UTC)
    except OverflowError:
        raise _range_error("end", out_of_range, str(end)) from None
    try:
        start_utc = utc(start) if start else end_utc - timedelta(days=1)
    except OverflowError:
        if start:
            raise _range_error("start", out_of_range, str(start)) from None
        raise _range_error("end", out_of_range, str(end)) from None
    if start_utc > end_utc:
        raise _range_error("start", "start must not be after end", start_utc.isoformat())
    return DateRange(start=start_utc, end=end_utc)


def list_infos(plugins: Sequence[ServerPlugin]) -> list[PluginInfo]:
    return [PluginInfo(id=p.id, name=p.name, description=p.description) for p in plugins]


async def summarise(
    plugins: Sequence[ServerPlugin],
    start: datetime | None,
    end: datetime | None,
    settings: Settings,
) -> Summaries:
    """Every plugin's summary. A bad range raises RequestValidationError."""
    window = _window(start, end)
    key = (window.start if start else None, window.end if end else None)
    results = await asyncio.gather(*(_summarise(p, key, window, settings) for p in plugins))
    return Summaries(range=window, results={p.id: r for p, r in zip(plugins, results, strict=True)})


def build_router(plugins: list[ServerPlugin]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/plugins", response_model=list[PluginInfo])
    async def list_plugins() -> list[PluginInfo]:
        return list_infos(plugins)

    @router.get("/api/summaries", response_model=Summaries)
    async def summaries(
        settings: Annotated[Settings, Depends(get_settings)],
        start: QueryDatetime = None,
        end: QueryDatetime = None,
    ) -> Summaries:
        return await summarise(plugins, start, end, settings)

    return router
