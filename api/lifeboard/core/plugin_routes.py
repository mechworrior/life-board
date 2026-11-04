"""Shared routes that expose the plugin registry and summaries."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from pydantic_core import to_jsonable_python
from sqlmodel import Session

from lifeboard.core.db import get_session
from lifeboard.core.plugin import Ctx, DateRange, ServerPlugin, Summary
from lifeboard.core.settings import Settings, get_settings

logger = logging.getLogger(__name__)

SUMMARY_TIMEOUT_S = 5.0


def _utc(value: datetime) -> datetime:
    # Naive values are treated as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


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


def build_router(plugins: list[ServerPlugin]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/plugins", response_model=list[PluginInfo])
    async def list_plugins() -> list[PluginInfo]:
        return [PluginInfo(id=p.id, name=p.name, description=p.description) for p in plugins]

    @router.get("/api/summaries", response_model=Summaries)
    async def summaries(
        session: Annotated[Session, Depends(get_session)],
        settings: Annotated[Settings, Depends(get_settings)],
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> Summaries:
        end = _utc(end) if end else datetime.now(UTC)
        start = _utc(start) if start else end - timedelta(days=1)
        if start > end:
            raise RequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("query", "start"),
                        "msg": "start must not be after end",
                        "input": start.isoformat(),
                    }
                ]
            )
        window = DateRange(start=start, end=end)
        ctx = Ctx(session=session, settings=settings)

        async def run(plugin: ServerPlugin) -> SummaryOk | SummaryError:
            try:
                summary = await asyncio.wait_for(
                    plugin.summary(ctx, window), timeout=SUMMARY_TIMEOUT_S
                )
            except TimeoutError:
                logger.warning("summary timed out for plugin %s", plugin.id)
                return SummaryError(status="error", kind="timeout", error="Summary timed out")
            except Exception:
                logger.exception("summary failed for plugin %s", plugin.id)
                return SummaryError(status="error", kind="failed", error="Summary failed")
            try:
                ok = SummaryOk(status="ok", summary=Summary.model_validate(summary))
                to_jsonable_python(ok)  # fail here, not while serialising the response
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
