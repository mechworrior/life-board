"""Daily background retry of pending NDL lookups."""

import logging

from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.core.plugin import Job
from lifeboard.plugins.library.ndl import NdlClient, new_http_client, retry_pending

logger = logging.getLogger(__name__)

RETRY_FIRST_DELAY = 5 * 60.0
RETRY_INTERVAL = 24 * 60 * 60.0


async def run_once() -> int:
    """Retry every pending lookup on a fresh session and client."""
    with Session(get_engine()) as session:
        async with new_http_client() as http:
            return await retry_pending(session, NdlClient(http))


async def run() -> None:
    logger.info("library retry resolved %d pending lookups", await run_once())


JOBS = [Job(name="retry", run=run, interval=RETRY_INTERVAL, first_delay=RETRY_FIRST_DELAY)]
