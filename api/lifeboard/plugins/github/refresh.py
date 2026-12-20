"""The background refresh: GitHub into our tables. Pages and summaries read only the tables."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, delete

from lifeboard.core.db import get_engine
from lifeboard.core.plugin import Job
from lifeboard.core.settings import get_settings
from lifeboard.plugins.github.client import (
    GithubClient,
    GithubError,
    NotReadable,
    new_http_client,
    sendable,
    wait_seconds,
)
from lifeboard.plugins.github.models import GithubItem, GithubState, Kind

logger = logging.getLogger(__name__)

# Personal repos only (Tony's decision): these, and those of the account the token belongs to.
OWNERS = ("mechworrior",)
KINDS: tuple[Kind, ...] = ("pr", "review", "issue")
MAX_CI = 30  # PRs to ask the CI state of, three requests each
REFRESH_INTERVAL = 10 * 60.0
REFRESH_FIRST_DELAY = 5.0
REFRESH_TIMEOUT_S = 5 * 60.0
MAX_WAIT = timedelta(days=1)  # whatever a rate limit header says


async def _fetch(client: GithubClient) -> tuple[list[GithubItem], GithubState]:
    login = await client.login()
    state = GithubState(login=login, unreadable_owners=[])
    items: list[GithubItem] = []
    for owner in {o.lower(): o for o in (*OWNERS, login)}.values():
        try:
            for kind in KINDS:
                found, complete = await client.search(kind, login, owner)
                items += found
                state.incomplete = state.incomplete or not complete
        except NotReadable:
            state.unreadable_owners = [*state.unreadable_owners, owner]
    prs = sorted((i for i in items if i.kind == "pr"), key=lambda i: i.updated_at, reverse=True)
    for n, pr in enumerate(prs):
        pr.ci = await client.ci(pr.repo, pr.number) if n < MAX_CI else "unknown"
    return items, state


def _save_error(session: Session, error: GithubError, now: datetime) -> None:
    state = session.get(GithubState, 1) or GithubState(unreadable_owners=[])
    state.error = error.kind
    state.retry_at = None
    if error.kind == "rate_limited":
        wait = timedelta(seconds=max(1.0, wait_seconds(error, now, state.limited)))
        state.retry_at = now + min(wait, MAX_WAIT)
        state.limited += 1
    session.add(state)
    session.commit()


async def refresh(session: Session, client: GithubClient, now: datetime) -> None:
    """Replace the stored items with GitHub's. When that fails, keep them and say why."""
    state = session.get(GithubState, 1)
    retry_at = state.retry_at if state else None
    session.rollback()  # no transaction open across the network calls
    if retry_at and now < retry_at:
        return
    try:
        async with asyncio.timeout(REFRESH_TIMEOUT_S):
            items, fresh = await _fetch(client)
    except TimeoutError:
        error = GithubError("unreachable")
    except GithubError as exc:
        error = exc
    else:
        fresh.refreshed_at = now
        session.exec(delete(GithubItem))
        session.add_all(items)
        session.merge(fresh)
        session.commit()
        logger.info("github refresh stored %d items", len(items))
        return
    logger.warning("github refresh failed: %s", error.kind)
    _save_error(session, error, now)


async def run() -> None:
    token = get_settings().github_token
    if not token:
        return
    now = datetime.now(UTC)
    with Session(get_engine()) as session:
        if not sendable(token):
            logger.warning("GITHUB_TOKEN holds characters no token has")
            _save_error(session, GithubError("token_rejected"), now)
            return
        async with new_http_client(token) as http:
            await refresh(session, GithubClient(http), now)


JOBS = [Job(name="refresh", run=run, interval=REFRESH_INTERVAL, first_delay=REFRESH_FIRST_DELAY)]
