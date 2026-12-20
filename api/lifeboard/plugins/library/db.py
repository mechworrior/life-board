"""The order in which other devices read the items."""

from datetime import UTC, datetime, timedelta

from sqlmodel import Session, func, select

from lifeboard.plugins.library.models import LibraryItem


def next_received_at(session: Session) -> datetime:
    """received_at for an item written now: later than every other item's, even when the clock
    ticks slowly or steps back. GET /changes pages by it, and a device that has read up to one
    row would never see a row written later with the same or an earlier time. Call it inside
    write_transaction, so no other writer can take the same one."""
    now = datetime.now(UTC)
    last = session.exec(select(func.max(LibraryItem.received_at))).one()
    return now if last is None else max(now, last + timedelta(microseconds=1))
