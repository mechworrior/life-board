"""Library dashboard summary and attention items."""

from datetime import UTC, date, datetime, timedelta

from sqlmodel import col, select

from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, Summary
from lifeboard.plugins.library.models import (
    OTHER_KINDS,
    LibraryItem,
    effective,
    is_book,
    kind_of,
    lookup_missed,
    stored_attrs,
)

PENDING_GRACE = timedelta(days=3)
LENT_LIMIT = timedelta(days=30)
RECENT_COUNT = 3
# Preorders (docs/plugins/ani-colle.md, section 4). "Did it arrive?" starts this long after a
# release day, or after the end of a release month; "Still waiting" snoozes it for SNOOZE.
ARRIVAL_AFTER_DAY = timedelta(days=3)
ARRIVAL_AFTER_MONTH = timedelta(days=7)
SNOOZE = timedelta(days=14)  # what the page adds to today; the server only reads the date
PAYMENT_BEFORE = timedelta(days=3)
# An arrived item that was never marked paid still owes the money, so these keep the payment
# reminder; a cancelled preorder, a gone item and a wish do not.
PAYING = ("preordered", "owned", "lent")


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


def _day(value: object) -> date | None:
    """A YYYY-MM-DD string from `attrs` as a date; anything else is none."""
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _release_ends(release: str | None) -> tuple[date, timedelta] | None:
    """The day the release is over and how long after it to ask "Did it arrive?": a release
    day itself plus 3 days, the last day of a release month plus 7. None when there is no
    release or it is not a date (a row that was stored before the check)."""
    if not release:
        return None
    try:
        if len(release) == 10:
            return date.fromisoformat(release), ARRIVAL_AFTER_DAY
        first = date.fromisoformat(f"{release}-01")
        following = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
        return following - timedelta(days=1), ARRIVAL_AFTER_MONTH
    except (ValueError, OverflowError):
        return None


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def arrival_check(item: LibraryItem, today: date) -> date | None:
    """The day "Did it arrive?" starts or started, when it shows today. Only a figure or goods
    preorder has one: a book's attrs hold no snooze and no payment date, so a preordered book
    gets no reminders (it still counts as "on order" in check_owned)."""
    if item.status != "preordered" or item.kind not in OTHER_KINDS:
        return None
    ends = _release_ends(item.release)
    if ends is None:
        return None
    try:
        starts = ends[0] + ends[1]
    except OverflowError:
        return None
    snooze = _day(stored_attrs(item).get("remind_after"))
    if snooze is not None:
        starts = max(starts, snooze)
    return starts if today >= starts else None


def payment_check(item: LibraryItem, today: date) -> date | None:
    """The payment day, when "Payment due" shows today: from 3 days before it until paid."""
    if item.status not in PAYING or item.kind not in OTHER_KINDS:
        return None
    attrs = stored_attrs(item)
    due = _day(attrs.get("payment_due"))
    if due is None or _day(attrs.get("paid_at")) is not None:
        return None
    try:
        starts = due - PAYMENT_BEFORE
    except OverflowError:  # a stored year 1: no reminder, the rest of the summary still shows
        return None
    return due if today >= starts else None


async def summary(ctx: Ctx, range: DateRange) -> Summary:
    """Counts, newest additions and attention items, ignoring deleted items."""
    start, end = _aware(range.start), _aware(range.end)
    # The preorder dates are days without a zone: the day of the end of the range, in UTC.
    today = end.astimezone(UTC).date()
    items = list(ctx.session.exec(select(LibraryItem).where(col(LibraryItem.deleted_at).is_(None))))
    books = [i for i in items if is_book(i)]
    recent = sorted(books, key=lambda i: i.created_at, reverse=True)[:RECENT_COUNT]
    # The keys that existed before figures and goods mean books only.
    metrics = {
        "owned": sum(i.status == "owned" for i in books),
        "wishlist": sum(i.status == "wishlist" for i in books),
        "lent": sum(i.status == "lent" for i in books),
        "added": sum(start <= i.created_at <= end for i in books),
        "by_kind": {
            kind: {
                status: sum(i.quantity for i in items if kind_of(i) == kind and i.status == status)
                for status in ("owned", "wishlist", "lent", "preordered")
            }
            for kind in ("book", "figure", "goods")
        },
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
    arrivals = payments = 0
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
        if (starts := arrival_check(item, today)) is not None:
            arrivals += 1
            attention.append(
                AttentionItem(
                    id=f"library-arrival-{item.id}",
                    title=f"Did it arrive? {_name(item)}",
                    detail=f"Release {item.release}",
                    due=_midnight(starts),
                    action="open",
                )
            )
        if (pay_on := payment_check(item, today)) is not None:
            payments += 1
            overdue = today > pay_on
            attention.append(
                AttentionItem(
                    id=f"library-payment-{item.id}",
                    title=f"Payment {'overdue' if overdue else 'due'}: {_name(item)}",
                    detail=f"{'Was due' if overdue else 'Due'} {pay_on.isoformat()}",
                    due=_midnight(pay_on),
                    action="open",
                )
            )
    metrics["preorders_to_check"] = arrivals
    metrics["payments_due"] = payments
    return Summary(metrics=metrics, attention=attention)
