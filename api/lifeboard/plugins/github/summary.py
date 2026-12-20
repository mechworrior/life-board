"""What the stored GitHub data says: the page's overview, summary() and entries()."""

from sqlmodel import Session, col, select

from lifeboard.core.plugin import (
    AttentionItem,
    Ctx,
    EntriesPage,
    EntriesQuery,
    Entry,
    Summary,
    ToolInputError,
)
from lifeboard.core.settings import Settings
from lifeboard.plugins.github.models import (
    ErrorKind,
    GithubItem,
    GithubItemOut,
    GithubOverview,
    GithubState,
    item_url,
    personal_owners,
)

# What to do about a token that GitHub refuses (TOKEN_ERRORS).
_TOKEN_ATTENTION: dict[ErrorKind, tuple[str, str]] = {
    "token_rejected": (
        "GitHub refused the token",
        "It is wrong, expired or revoked. docs/OPERATIONS.md says how to make a new one.",
    ),
    "forbidden": (
        "The GitHub token lacks a permission",
        "docs/OPERATIONS.md lists the ones it needs.",
    ),
}


def _out(item: GithubItem) -> GithubItemOut:
    return GithubItemOut(url=item_url(item), **item.model_dump(exclude={"kind"}))


def overview(session: Session, settings: Settings) -> GithubOverview:
    """Without a token the stored items are left out: nothing would ever update them."""
    if not settings.github_token:
        return GithubOverview(status="not_configured")
    state = session.get(GithubState, 1)
    if state is None:
        return GithubOverview(status="waiting")
    newest_first = select(GithubItem).order_by(
        col(GithubItem.updated_at).desc(), col(GithubItem.repo), col(GithubItem.number)
    )
    items = list(session.exec(newest_first))
    return GithubOverview(
        status="error" if state.error else "ok",
        **state.model_dump(exclude={"id", "limited", "retry_at"}),
        pull_requests=[_out(i) for i in items if i.kind == "pr"],
        review_requests=[_out(i) for i in items if i.kind == "review"],
        assigned_issues=[_out(i) for i in items if i.kind == "issue"],
    )


async def summary(ctx: Ctx) -> Summary:
    """Counts are null until a first refresh has worked, and while the token can read no owner:
    0 would read as "nothing to do"."""
    now = overview(ctx.session, ctx.settings)
    known = now.refreshed_at is not None and len(now.unreadable_owners) < len(
        personal_owners(now.login or "")
    )
    failing = [pr for pr in now.pull_requests if pr.ci == "failing"]
    return Summary(
        metrics={
            "status": now.status,
            "error": now.error,
            "refreshed_at": now.refreshed_at.isoformat() if now.refreshed_at else None,
            "incomplete": now.incomplete,
            "unreadable_owners": now.unreadable_owners,
            "open_prs": len(now.pull_requests) if known else None,
            "failing_prs": len(failing) if known else None,
            "review_requests": len(now.review_requests) if known else None,
            "assigned_issues": len(now.assigned_issues) if known else None,
        },
        attention=[
            *_token_attention(now.error),
            *(_attention("review", "Review", pr) for pr in now.review_requests),
            *(_attention("ci", "CI failing on", pr) for pr in failing),
        ],
    )


def _token_attention(error: ErrorKind | None) -> list[AttentionItem]:
    if error not in _TOKEN_ATTENTION:
        return []
    title, detail = _TOKEN_ATTENTION[error]
    return [AttentionItem(id="github-token", title=title, detail=detail, action="open")]


def _attention(kind: str, label: str, pr: GithubItemOut) -> AttentionItem:
    return AttentionItem(
        id=f"github-{kind}-{pr.repo}#{pr.number}",
        title=f"{label} PR #{pr.number}: {pr.title}",
        detail=pr.repo,
        action="open",
    )


def _missing(now: GithubOverview) -> str | None:
    """Why there may be more than what is stored."""
    if now.unreadable_owners:
        return f"the token cannot read the repos of {' and '.join(now.unreadable_owners)}"
    return "GitHub did not send everything" if now.incomplete else None


async def entries(ctx: Ctx, query: EntriesQuery) -> EntriesPage:
    """Open items, newest first by when they were opened. There are a few hundred at most."""
    now = overview(ctx.session, ctx.settings)
    if now.refreshed_at is None:  # an empty page would read as "nothing is open"
        raise ToolInputError(
            "GitHub is not set up on this server: GITHUB_TOKEN is not set."
            if now.status == "not_configured"
            else "Nothing has been read from GitHub yet; get_summary says why."
        )
    kinds = {
        "pull_request": now.pull_requests,
        "review_request": now.review_requests,
        "assigned_issue": now.assigned_issues,
    }
    missing = _missing(now)
    q = query.q.casefold() if query.q is not None else ""
    found = [
        Entry(
            id=f"{kind}:{i.repo}#{i.number}",
            title=i.title,
            detail=f"{i.repo}#{i.number}",
            timestamp=i.created_at,
            data={
                "kind": kind,
                "url": i.url,
                "author": i.author,
                "draft": i.draft,
                "ci": i.ci,
                "updated_at": i.updated_at.isoformat(),
                "as_of": now.refreshed_at.isoformat(),
                # True: other items may be missing, and this one may be older than as_of.
                "list_incomplete": missing is not None,
            },
        )
        for kind, items in kinds.items()
        for i in items
        if q in i.title.casefold() or q in f"{i.repo}#{i.number}".casefold()
    ]
    found = [
        e
        for e in found
        if (query.start is None or e.timestamp >= query.start)
        and (query.end is None or e.timestamp <= query.end)
        and (query.after is None or (e.timestamp, e.id) < (query.after.timestamp, query.after.id))
    ]
    if missing and not found and query.after is None:
        raise ToolInputError(f"Nothing found, but the list is incomplete: {missing}.")
    found.sort(key=lambda e: (e.timestamp, e.id), reverse=True)
    return EntriesPage(entries=found[: query.limit], more=len(found) > query.limit)
