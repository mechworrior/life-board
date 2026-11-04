"""Shared routes that expose the plugin registry and summaries."""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from pydantic_core import to_jsonable_python
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.core.plugin import Ctx, DateRange, ServerPlugin, Summary
from lifeboard.core.settings import Settings, get_settings

logger = logging.getLogger(__name__)

SUMMARY_TIMEOUT_S = 5.0
# Own pool so a hung plugin thread cannot starve anything else.
_EXECUTOR = ThreadPoolExecutor(max_workers=32, thread_name_prefix="summary")


def _utc(value: datetime) -> datetime:
    # Naive values are treated as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _range_error(loc: str, msg: str, value: str) -> RequestValidationError:
    return RequestValidationError(
        [{"type": "value_error", "loc": ("query", loc), "msg": msg, "input": value}]
    )


class _PluginCancelled(Exception):
    """A plugin raised CancelledError; reported as an ordinary failure."""


def _run_plugin(plugin: ServerPlugin, window: DateRange, settings: Settings) -> Summary:
    # Worker thread: own event loop and own session per plugin.
    session = Session(get_engine())
    try:
        return asyncio.run(plugin.summary(Ctx(session=session, settings=settings), window))
    except asyncio.CancelledError as exc:
        session.rollback()
        raise _PluginCancelled from exc
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


class PluginInfo(BaseModel):
    id: str
    name: str
    description: str


class SummaryOk(BaseModel):
    status: Literal["ok"]
    summary: Summary


class SummaryError(BaseModel):
    status: Literal["error"]
    kind: Literal["failed", "timeout", "invalid"]
    error: str


SummaryResult = Annotated[SummaryOk | SummaryError, Field(discriminator="status")]


class Summaries(BaseModel):
    range: DateRange
    results: dict[str, SummaryResult]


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
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> Summaries:
        window = _window(start, end)
        loop = asyncio.get_running_loop()

        async def run(plugin: ServerPlugin) -> SummaryOk | SummaryError:
            try:
                summary = await asyncio.wait_for(
                    loop.run_in_executor(_EXECUTOR, _run_plugin, plugin, window, settings),
                    timeout=SUMMARY_TIMEOUT_S,
                )
            except TimeoutError:
                logger.warning("summary timed out for plugin %s", plugin.id)
                return SummaryError(status="error", kind="timeout", error="Summary timed out")
            except Exception:
                logger.exception("summary failed for plugin %s", plugin.id)
                return SummaryError(status="error", kind="failed", error="Summary failed")
            try:
                ok = SummaryOk(status="ok", summary=Summary.model_validate(summary))
                # Fail here, not while serialising; NaN/inf are not valid JSON.
                json.dumps(ok.model_dump(), allow_nan=False, default=to_jsonable_python)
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
