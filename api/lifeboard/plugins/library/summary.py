"""Library dashboard summary and attention items."""

from datetime import UTC, datetime, timedelta

from sqlmodel import col, select

from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, Summary
from lifeboard.plugins.library.models import LibraryItem, effective, lookup_missed

PENDING_GRACE = timedelta(days=3)
LENT_LIMIT = timedelta(days=30)
RECENT_COUNT = 3


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _name(item: LibraryItem) -> str:
    return effective(item, "title") or "(untitled)"


def _to_fill_in(item: LibraryItem) -> bool:
    """NDL does not have it, its title or author is missing, and I have not saved it since."""
    return (
        lookup_missed(item)
        and not (item.title and item.creators)
        and item.metadata_fetched_at is not None
        and item.updated_at < item.metadata_fetched_at
    )


async def summary(ctx: Ctx, range: DateRange) -> Summary:
    """Counts, newest additions and attention items, ignoring deleted items."""
    start, end = _aware(range.start), _aware(range.end)
    items = list(ctx.session.exec(select(LibraryItem).where(col(LibraryItem.deleted_at).is_(None))))
    recent = sorted(items, key=lambda i: i.created_at, reverse=True)[:RECENT_COUNT]
    metrics = {
        "owned": sum(i.status == "owned" for i in items),
        "wishlist": sum(i.status == "wishlist" for i in items),
        "lent": sum(i.status == "lent" for i in items),
        "added": sum(start <= i.created_at <= end for i in items),
        "recent": [
            {
                "id": i.id,
                "title": _name(i),
                "series_index": effective(i, "series_index"),
                "created_at": i.created_at.isoformat(),
            }
            for i in recent
        ],
    }
    attention: list[AttentionItem] = []
    for item in items:
        if item.metadata_pending and item.created_at < end - PENDING_GRACE:
            attention.append(
                AttentionItem(
                    id=f"library-pending-{item.id}",
                    title=f"Lookup still pending: {_name(item)}",
                    detail=item.isbn13,
                    action="open",
                )
            )
        if _to_fill_in(item):
            attention.append(
                AttentionItem(
                    id=f"library-not-found-{item.id}",
                    title=f"Not found, fill in by hand: {_name(item)}",
                    detail=item.isbn13,
                    action="open",
                )
            )
        if item.status == "lent" and item.lent_at and item.lent_at < end - LENT_LIMIT:
            attention.append(
                AttentionItem(
                    id=f"library-lent-{item.id}",
                    title=f"Lent for over 30 days: {_name(item)}",
                    detail=item.lent_to,
                    due=item.lent_at + LENT_LIMIT,
                    action="open",
                )
            )
    return Summary(metrics=metrics, attention=attention)
