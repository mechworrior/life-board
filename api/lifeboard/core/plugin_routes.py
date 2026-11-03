"""Shared routes that expose the plugin registry and summaries."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session

from lifeboard.core.db import get_session
from lifeboard.core.plugin import Ctx, DateRange, ServerPlugin, Summary
from lifeboard.core.settings import Settings, get_settings

logger = logging.getLogger(__name__)


class PluginInfo(BaseModel):
    id: str
    name: str
    description: str


class SummaryOk(BaseModel):
    status: Literal["ok"]
    summary: Summary


class SummaryError(BaseModel):
    status: Literal["error"]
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
        end = end or datetime.now(UTC)
        start = start or end - timedelta(days=1)
        if start > end:
            raise HTTPException(status_code=422, detail="start must not be after end")
        window = DateRange(start=start, end=end)
        ctx = Ctx(session=session, settings=settings)

        async def run(plugin: ServerPlugin) -> SummaryOk | SummaryError:
            try:
                return SummaryOk(status="ok", summary=await plugin.summary(ctx, window))
            except Exception as exc:
                logger.exception("summary failed for plugin %s", plugin.id)
                return SummaryError(status="error", error=f"{type(exc).__name__}: {exc}")

        results = await asyncio.gather(*(run(p) for p in plugins))
        return Summaries(
            range=window, results={p.id: r for p, r in zip(plugins, results, strict=True)}
        )

    return router
