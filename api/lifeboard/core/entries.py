"""The body of `entries()` for a plugin that searches its rows in Python (ADR 0016)."""

from collections.abc import Callable
from itertools import islice

from sqlmodel import Session, SQLModel, col, select, tuple_

from lifeboard.core.plugin import EntriesPage, EntriesQuery, Entry


def entries_page[Row: SQLModel](
    session: Session,
    model: type[Row],
    query: EntriesQuery,
    texts: Callable[[Row], list[str | None]],
    entry: Callable[[Row], Entry],
) -> EntriesPage:
    """The rows that are not deleted, newest first by `created_at`, which no edit moves. `query.q`
    is looked for in each row's `texts`. For a table with `id`, `created_at` and `deleted_at`."""
    created_at, id = col(model.created_at), col(model.id)
    stmt = select(model).where(col(model.deleted_at).is_(None))
    if query.start is not None:
        stmt = stmt.where(created_at >= query.start)
    if query.end is not None:
        stmt = stmt.where(created_at <= query.end)
    if query.after is not None:
        stmt = stmt.where(tuple_(created_at, id) < (query.after.timestamp, query.after.id))
    stmt = stmt.order_by(created_at.desc(), id.desc())
    q = (query.q or "").strip().casefold()
    # Filtered here: SQLite's LIKE ignores case for ASCII only, and stops at a NUL.
    found = (r for r in session.exec(stmt) if any(q in (t or "").casefold() for t in texts(r)))
    page = list(islice(found, query.limit + 1))
    return EntriesPage(
        entries=[entry(r) for r in page[: query.limit]], more=len(page) > query.limit
    )
