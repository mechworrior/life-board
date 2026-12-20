"""The background refresh: GitHub into our tables. Pages and summaries read only the tables."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, delete, select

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
from lifeboard.plugins.github.models import (
    TOKEN_ERRORS,
    GithubItem,
    GithubState,
    Kind,
    personal_owners,
)

logger = logging.getLogger(__name__)

KINDS: tuple[Kind, ...] = ("pr", "review", "issue")
MAX_CI = 30  # PRs to ask the CI state of, three requests each
REFRESH_INTERVAL = 10 * 60.0
REFRESH_FIRST_DELAY = 5.0
REFRESH_TIMEOUT_S = 5 * 60.0
MAX_WAIT = timedelta(days=1)  # whatever a rate limit header says


Search = tuple[str, Kind]  # an owner in lower case, and what to find in their repos


async def _fetch(client: GithubClient) -> tuple[list[GithubItem], GithubState, set[Search]]:
    """What GitHub has now, and the searches that may have missed something."""
    login = await client.login()
    state = GithubState(login=login, unreadable_owners=[])
    items: list[GithubItem] = []
    owners = personal_owners(login)
    unfinished: set[Search] = {(owner.lower(), kind) for owner in owners for kind in KINDS}
    for owner in owners:
        try:
            for kind in KINDS:
                found, complete = await client.search(kind, login, owner)
                items += found
                if complete:
                    unfinished.discard((owner.lower(), kind))
                state.incomplete = state.incomplete or not complete
        except NotReadable:
            state.unreadable_owners = [*state.unreadable_owners, owner]
    prs = sorted((i for i in items if i.kind == "pr"), key=lambda i: i.updated_at, reverse=True)
    for n, pr in enumerate(prs):
        pr.ci = await client.ci(pr.repo, pr.number) if n < MAX_CI else "unknown"
    return items, state, unfinished


def _save_error(session: Session, error: GithubError, now: datetime) -> None:
    state = session.get(GithubState, 1) or GithubState(unreadable_owners=[])
    if error.kind in TOKEN_ERRORS or state.error not in TOKEN_ERRORS:
        state.error = error.kind
    state.retry_at = None
    if error.kind == "rate_limited":
        wait = timedelta(seconds=max(1.0, wait_seconds(error, now, state.limited)))
        state.retry_at = now + min(wait, MAX_WAIT)
        state.limited += 1
    session.add(state)
    session.commit()


def _save(
    session: Session,
    items: list[GithubItem],
    fresh: GithubState,
    unfinished: set[Search],
    now: datetime,
) -> None:
    """Only a search that saw everything can say that a stored item is closed. What an
    unfinished one did not find stays as it was, until a later search is complete."""
    old = session.get(GithubState, 1)
    same_account = old is not None and old.login == fresh.login
    if len(fresh.unreadable_owners) < len(personal_owners(fresh.login or "")):
        fresh.refreshed_at = now
    else:  # nothing was read at all
        fresh.error = "forbidden"
        fresh.refreshed_at = old.refreshed_at if old and same_account else None
    found = {(i.kind, i.repo, i.number) for i in items}
    kept = [
        GithubItem(**i.model_dump())
        for i in session.exec(select(GithubItem))
        if same_account
        and (i.repo.partition("/")[0].lower(), i.kind) in unfinished
        and (i.kind, i.repo, i.number) not in found
    ]
    session.exec(delete(GithubItem))
    session.add_all([*items, *kept])
    session.merge(fresh)
    session.commit()
    logger.info("github refresh found %d items and kept %d older ones", len(items), len(kept))


async def refresh(session: Session, client: GithubClient, now: datetime) -> None:
    """Bring the stored items up to date. When that fails, keep them and say why."""
    state = session.get(GithubState, 1)
    retry_at = state.retry_at if state else None
    session.rollback()  # no transaction open across the network calls
    if retry_at and now < retry_at:
        return
    try:
        async with asyncio.timeout(REFRESH_TIMEOUT_S):
            items, fresh, unfinished = await _fetch(client)
    except TimeoutError:
        error = GithubError("unreachable")
    except GithubError as exc:
        error = exc
    else:
        _save(session, items, fresh, unfinished, now)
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
