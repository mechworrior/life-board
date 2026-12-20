"""Daily background retry of pending NDL lookups, run from the router lifespan."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.plugins.library.ndl import NdlClient, new_http_client, retry_pending

logger = logging.getLogger(__name__)

RETRY_FIRST_DELAY = 5 * 60.0
RETRY_INTERVAL = 24 * 60 * 60.0


async def run_once() -> int:
    """Retry every pending lookup on a fresh session and client."""
    with Session(get_engine()) as session:
        async with new_http_client() as http:
            return await retry_pending(session, NdlClient(http))


async def _loop() -> None:
    await asyncio.sleep(RETRY_FIRST_DELAY)
    while True:
        try:
            logger.info("library retry resolved %d pending lookups", await run_once())
        except Exception:
            logger.exception("library retry failed")
        await asyncio.sleep(RETRY_INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_loop())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
