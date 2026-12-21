"""Library records for the agent: `entries()` (the get_entries MCP tool) and ItemFacts."""

from typing import Any

from pydantic import BaseModel
from sqlalchemy import tuple_
from sqlmodel import col, select

from lifeboard.core.plugin import Ctx, EntriesPage, EntriesQuery, Entry, ToolInputError
from lifeboard.plugins.library.fts import search_item_ids
from lifeboard.plugins.library.models import LibraryItem, effective, kind_of


class ItemFacts(BaseModel):
    """What an agent needs to know about one book, figure or goods item. A figure's `creators` is
    empty and its `volume` is None: those are a book's."""

    id: str
    title: str
    kind: str  # book, figure or goods; an older kind reads as book
    status: str
    franchise: str | None
    series: str | None
    volume: str | None
    creators: list[str]
    isbn13: str | None
    jan: str | None
    lent_to: str | None


def facts(item: LibraryItem) -> ItemFacts:
    creators: list[dict[str, Any]] = effective(item, "creators") or []
    return ItemFacts(
        id=item.id,
        title=effective(item, "title") or "(untitled)",
        kind=kind_of(item),
        status=item.status,
        franchise=item.franchise,
        series=effective(item, "series"),
        volume=effective(item, "series_index"),
        creators=[c["name"] for c in creators if c.get("name")],
        isbn13=item.isbn13,
        jan=item.jan,
        lent_to=item.lent_to,
    )


async def entries(ctx: Ctx, query: EntriesQuery) -> EntriesPage:
    """Books, figures and goods that are not deleted, newest first by when they were added: an
    edit moves none."""
    key = tuple_(col(LibraryItem.created_at), col(LibraryItem.id))
    stmt = select(LibraryItem).where(col(LibraryItem.deleted_at).is_(None))
    if query.q is not None:
        if "\0" in query.q:  # ends the query string inside SQLite's FTS5
            raise ToolInputError("q: NUL is not allowed")
        stmt = stmt.where(col(LibraryItem.id).in_(search_item_ids(ctx.session, query.q)))
    if query.start is not None:
        stmt = stmt.where(col(LibraryItem.created_at) >= query.start)
    if query.end is not None:
        stmt = stmt.where(col(LibraryItem.created_at) <= query.end)
    if query.after is not None:
        stmt = stmt.where(key < (query.after.timestamp, query.after.id))
    stmt = stmt.order_by(col(LibraryItem.created_at).desc(), col(LibraryItem.id).desc())
    items = list(ctx.session.exec(stmt.limit(query.limit + 1)))
    return EntriesPage(
        entries=[_entry(i) for i in items[: query.limit]], more=len(items) > query.limit
    )


def _entry(item: LibraryItem) -> Entry:
    found = facts(item)
    return Entry(
        id=found.id,
        title=found.title,
        detail=effective(item, "subtitle"),
        timestamp=item.created_at,
        data=found.model_dump(exclude={"id", "title"}),
    )
