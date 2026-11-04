"""Shared routes that expose the plugin registry and summaries."""

import asyncio
import contextlib
import contextvars
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, BeforeValidator, Field
from pydantic_core import to_jsonable_python
from sqlmodel import Session

from lifeboard.core.db import get_summary_engine
from lifeboard.core.plugin import Ctx, DateRange, ServerPlugin, Summary
from lifeboard.core.settings import Settings, get_settings

logger = logging.getLogger(__name__)

SUMMARY_TIMEOUT_S = 5.0

# Plugin id -> future of the summary still running for it (at most one per plugin).
_inflight: dict[str, asyncio.Future[Summary]] = {}
_inflight_lock = threading.Lock()


def reset_inflight() -> None:
    with _inflight_lock:
        _inflight.clear()


def _utc(value: datetime) -> datetime:
    # Naive values are treated as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _range_error(loc: str, msg: str, value: str) -> RequestValidationError:
    return RequestValidationError(
        [{"type": "value_error", "loc": ("query", loc), "msg": msg, "input": value}]
    )


class PluginFailed(Exception):
    """summary() raised; BaseExceptions (SystemExit, CancelledError, ...) end up here too."""


def _run_plugin(plugin: ServerPlugin, window: DateRange, settings: Settings) -> Summary:
    # Worker thread: own event loop and own read-only session per call.
    try:
        session = Session(get_summary_engine())
        try:
            return asyncio.run(plugin.summary(Ctx(session=session, settings=settings), window))
        finally:
            session.rollback()
            session.close()
    except BaseException as exc:
        raise PluginFailed(type(exc).__name__) from exc


def _start(
    plugin: ServerPlugin, window: DateRange, settings: Settings
) -> asyncio.Future[Summary] | None:
    """Start summary() on a daemon thread; None if the plugin's previous call still runs."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[Summary] = loop.create_future()
    with _inflight_lock:
        if plugin.id in _inflight:
            return None
        _inflight[plugin.id] = fut

    def settle(result: Summary | None, error: BaseException | None) -> None:
        if fut.done():
            return
        if error is None:
            fut.set_result(result)
        else:
            fut.set_exception(error)

    def worker() -> None:
        result, error = None, None
        try:
            result = _run_plugin(plugin, window, settings)
        except BaseException as exc:
            error = exc
        # Clear before handing back, so the next request can start a new call.
        with _inflight_lock:
            if _inflight.get(plugin.id) is fut:
                del _inflight[plugin.id]
        # RuntimeError: the loop has closed (shutdown) and nobody is waiting.
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(settle, result, error)

    context = contextvars.copy_context()
    threading.Thread(
        target=context.run, args=(worker,), name=f"summary-{plugin.id}", daemon=True
    ).start()
    return fut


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


def _iso_only(value: object) -> object:
    # Pydantic would read a bare number as a Unix timestamp.
    try:
        float(str(value))
    except ValueError:
        return value
    raise ValueError("expected an ISO-8601 datetime, not a number")


QueryDatetime = Annotated[datetime | None, BeforeValidator(_iso_only)]


def _finite_int(text: str) -> int:
    value = int(text)
    float(value)  # OverflowError if a JS double can't hold it
    return value


def _window(start: datetime | None, end: datetime | None) -> DateRange:
    out_of_range = "datetime is out of the supported range"
    try:
        end_utc = _utc(end) if end else datetime.now(UTC)
    except OverflowError:
        raise _range_error("end", out_of_range, str(end)) from None
    try:
        start_utc = _utc(start) if start else end_utc - timedelta(days=1)
    except OverflowError:
        if start:
            raise _range_error("start", out_of_range, str(start)) from None
        raise _range_error("end", out_of_range, str(end)) from None
    if start_utc > end_utc:
        raise _range_error("start", "start must not be after end", start_utc.isoformat())
    return DateRange(start=start_utc, end=end_utc)


def build_router(plugins: list[ServerPlugin]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/plugins", response_model=list[PluginInfo])
    async def list_plugins() -> list[PluginInfo]:
        return [PluginInfo(id=p.id, name=p.name, description=p.description) for p in plugins]

    @router.get("/api/summaries", response_model=Summaries)
    async def summaries(
        settings: Annotated[Settings, Depends(get_settings)],
        start: QueryDatetime = None,
        end: QueryDatetime = None,
    ) -> Summaries:
        window = _window(start, end)

        async def run(plugin: ServerPlugin) -> SummaryOk | SummaryError:
            fut = _start(plugin, window, settings)
            if fut is None:
                logger.warning("summary still running for plugin %s", plugin.id)
                return SummaryError(status="error", kind="busy", error="Summary still running")
            try:
                summary = await asyncio.wait_for(asyncio.shield(fut), SUMMARY_TIMEOUT_S)
            except TimeoutError:
                logger.warning("summary timed out for plugin %s", plugin.id)
                return SummaryError(status="error", kind="timeout", error="Summary timed out")
            except Exception:
                logger.exception("summary failed for plugin %s", plugin.id)
                return SummaryError(status="error", kind="failed", error="Summary failed")
            try:
                ok = SummaryOk(status="ok", summary=Summary.model_validate(summary))
                # Fail here, not while serialising; NaN/inf are not valid JSON.
                dumped = json.dumps(ok.model_dump(), allow_nan=False, default=to_jsonable_python)
                json.loads(dumped, parse_int=_finite_int)
            except Exception:
                logger.exception("summary returned invalid data for plugin %s", plugin.id)
                return SummaryError(
                    status="error", kind="invalid", error="Summary returned invalid data"
                )
            return ok

        results = await asyncio.gather(*(run(p) for p in plugins))
        return Summaries(
            range=window, results={p.id: r for p, r in zip(plugins, results, strict=True)}
        )

    return router
