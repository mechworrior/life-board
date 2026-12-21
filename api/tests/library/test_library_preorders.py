"""Preorder reminders (docs/plugins/ani-colle.md, section 4): each one starts and stops on the
right day. The summary reads only the range it is given, never the clock."""

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest

from lifeboard.core.plugin import Ctx, DateRange
from lifeboard.core.settings import get_settings
from lifeboard.plugins.library.models import LibraryItem
from lifeboard.plugins.library.summary import summary

CREATED = datetime(2026, 12, 1, tzinfo=UTC)


def _row(item_id: str = "p", status: str = "preordered", **kw) -> LibraryItem:
    kw.setdefault("kind", "figure")
    kw.setdefault("title", "Frieren")
    return LibraryItem(
        id=item_id,
        status=status,
        created_at=CREATED,
        updated_at=CREATED,
        received_at=CREATED,
        **kw,
    )


def _at(library_session, when: str):
    """The summary on a day: `when` is YYYY-MM-DD, or YYYY-MM-DDTHH:MM for a time of day."""
    end = datetime.fromisoformat(when).replace(tzinfo=UTC)
    return asyncio.run(
        summary(
            Ctx(session=library_session, settings=get_settings()),
            DateRange(start=end - timedelta(days=7), end=end),
        )
    )


def _ids(result) -> list[str]:
    return [a.id for a in result.attention if a.id.startswith(("library-arrival", "library-pay"))]


def _arrives(library_session, when: str, item_id: str = "p") -> bool:
    return f"library-arrival-{item_id}" in _ids(_at(library_session, when))


def _add(session, *rows: LibraryItem) -> None:
    session.add_all(rows)
    session.commit()


def test_a_release_day_asks_three_days_later(library_session) -> None:
    _add(library_session, _row(release="2027-03-15"))
    assert not _arrives(library_session, "2027-03-15")
    assert not _arrives(library_session, "2027-03-17T23:59")
    assert _arrives(library_session, "2027-03-18")
    assert _arrives(library_session, "2027-06-01")  # and keeps asking
    item = _at(library_session, "2027-03-18").attention[0]
    assert item.title == "Did it arrive? Frieren"
    assert item.action == "open"
    assert item.due == datetime(2027, 3, 18, tzinfo=UTC)


@pytest.mark.parametrize(
    ("release", "first_day"),
    [
        ("2027-03", "2027-04-07"),  # the month ends on the 31st
        ("2027-04", "2027-05-07"),  # on the 30th
        ("2027-02", "2027-03-07"),  # on the 28th
        ("2028-02", "2028-03-07"),  # a leap year: the 29th
        ("2026-12", "2027-01-07"),  # across the new year
    ],
)
def test_a_release_month_asks_seven_days_after_it_ends(
    library_session, release: str, first_day: str
) -> None:
    _add(library_session, _row(release=release))
    day = date.fromisoformat(first_day)
    assert not _arrives(library_session, f"{day - timedelta(days=1)}T23:59")
    assert _arrives(library_session, first_day)


def test_a_snooze_holds_it_back_until_the_day_it_names(library_session) -> None:
    # Due from 2027-03-18; "Still waiting" on 03-20 sets remind_after to 04-03.
    _add(library_session, _row(release="2027-03-15", attrs={"remind_after": "2027-04-03"}))
    assert not _arrives(library_session, "2027-03-20")
    assert not _arrives(library_session, "2027-04-02T23:59")
    assert _arrives(library_session, "2027-04-03")
    # A snooze that ended before the rule starts changes nothing.
    _add(library_session, _row("q", release="2027-03-15", attrs={"remind_after": "2027-03-01"}))
    assert not _arrives(library_session, "2027-03-17", "q")
    assert _arrives(library_session, "2027-03-18", "q")


def test_a_slip_restarts_it_and_keeps_the_first_date(library_session) -> None:
    row = _row(release="2027-03-15", attrs={"release_first": "2027-03-15"})
    _add(library_session, row)
    assert _arrives(library_session, "2027-03-18")
    row.release = "2027-06-10"  # delayed: the page also clears remind_after
    library_session.add(row)
    library_session.commit()
    assert not _arrives(library_session, "2027-03-18")
    assert not _arrives(library_session, "2027-06-12T23:59")
    assert _arrives(library_session, "2027-06-13")
    assert row.attrs["release_first"] == "2027-03-15"


def test_no_release_means_no_arrival_reminder(library_session) -> None:
    _add(
        library_session,
        _row("none", release=None),
        _row("later", release="2027-03-15"),
    )
    row = library_session.get(LibraryItem, "later")
    assert row is not None
    row.release = None  # "delayed, TBD"
    library_session.add(row)
    library_session.commit()
    assert _ids(_at(library_session, "2030-01-01")) == []


def test_unreadable_releases_never_remind_or_fail(library_session) -> None:
    _add(
        library_session,
        _row("a", release="2027 spring"),
        _row("b", release="9999-12"),
        _row("c", release="2027-13"),
        _row("d", release="2027-02-30"),
        _row("e", release="2027-03-15", attrs={"remind_after": "soon"}),
    )
    assert _ids(_at(library_session, "2100-01-01")) == ["library-arrival-e"]


@pytest.mark.parametrize("status", ["owned", "cancelled", "gone", "wishlist", "lent"])
def test_arrival_stops_when_the_status_changes(library_session, status: str) -> None:
    _add(library_session, _row(release="2027-03-15"))
    assert _arrives(library_session, "2027-04-01")
    row = library_session.get(LibraryItem, "p")
    assert row is not None
    row.status = status
    library_session.add(row)
    library_session.commit()
    assert not _arrives(library_session, "2027-04-01")


def test_a_deleted_row_and_a_book_never_remind(library_session) -> None:
    _add(
        library_session,
        _row("gone", release="2027-03-15", deleted_at=CREATED),
        # A book has no preorder attrs, so no snooze or payment: it gets no reminders at all.
        _row("book", kind="book", release="2027-03-15", attrs={"remind_after": "2020-01-01"}),
        _row("book2", kind="magazine", release="2027-03-15"),
        _row("goods", kind="goods", release="2027-03-15"),
    )
    assert _ids(_at(library_session, "2027-04-01")) == ["library-arrival-goods"]


def test_payment_starts_three_days_before_and_turns_overdue(library_session) -> None:
    _add(library_session, _row(attrs={"payment_due": "2027-03-10"}))
    pay = "library-payment-p"
    assert pay not in _ids(_at(library_session, "2027-03-06T23:59"))
    start = next(a for a in _at(library_session, "2027-03-07").attention if a.id == pay)
    assert start.title == "Payment due: Frieren"
    assert start.detail == "Due 2027-03-10"
    assert start.due == datetime(2027, 3, 10, tzinfo=UTC)
    on_the_day = next(a for a in _at(library_session, "2027-03-10T23:59").attention if a.id == pay)
    assert on_the_day.title == "Payment due: Frieren"
    late = next(a for a in _at(library_session, "2027-03-11").attention if a.id == pay)
    assert late.title == "Payment overdue: Frieren"
    assert late.detail == "Was due 2027-03-10"
    assert pay in _ids(_at(library_session, "2028-01-01"))  # and it stays


def test_payment_stops_when_paid_or_cancelled(library_session) -> None:
    _add(library_session, _row(attrs={"payment_due": "2027-03-10"}))
    pay = "library-payment-p"
    assert pay in _ids(_at(library_session, "2027-03-20"))
    row = library_session.get(LibraryItem, "p")
    assert row is not None
    row.attrs = {"payment_due": "2027-03-10", "paid_at": "2027-03-12"}
    library_session.add(row)
    library_session.commit()
    assert pay not in _ids(_at(library_session, "2027-03-20"))
    row.attrs = {"payment_due": "2027-03-10"}
    row.status = "cancelled"
    library_session.add(row)
    library_session.commit()
    assert pay not in _ids(_at(library_session, "2027-03-20"))


def test_an_arrived_item_still_asks_for_an_unpaid_payment(library_session) -> None:
    # Arriving does not mean paying: only paid_at ends it.
    _add(library_session, _row(status="owned", attrs={"payment_due": "2027-03-10"}))
    assert "library-payment-p" in _ids(_at(library_session, "2027-03-20"))
    assert "library-arrival-p" not in _ids(_at(library_session, "2027-03-20"))


def test_the_tile_counts_what_needs_a_look(library_session) -> None:
    _add(
        library_session,
        _row("a", release="2027-03-15"),
        _row("b", release="2027-03", attrs={"payment_due": "2027-04-01"}),
        _row("c", release="2027-09-01", attrs={"payment_due": "2027-09-30"}),
    )
    early = _at(library_session, "2027-03-20").metrics
    assert (early["preorders_to_check"], early["payments_due"]) == (1, 0)
    later = _at(library_session, "2027-04-08").metrics
    assert (later["preorders_to_check"], later["payments_due"]) == (2, 1)
    assert _ids(_at(library_session, "2027-04-08")) == [
        "library-arrival-a",
        "library-arrival-b",
        "library-payment-b",
    ]
    assert _at(library_session, "2026-01-01").metrics["preorders_to_check"] == 0


def test_only_the_range_decides(library_session) -> None:
    """The same rows give the same answer for the same range, whatever the clock says."""
    _add(library_session, _row(release="2027-03-15", attrs={"payment_due": "2027-03-20"}))
    first = _at(library_session, "2027-03-19")
    again = _at(library_session, "2027-03-19")
    assert first == again
    assert _ids(_at(library_session, "2020-01-01")) == []


@pytest.mark.parametrize("day", ["0001-01-01", "0001-01-02", "0001-01-03", "9999-12-31"])
@pytest.mark.parametrize("field", ["payment_due", "remind_after", "paid_at"])
def test_a_stored_date_nobody_can_use_never_breaks_the_summary(library_session, field, day) -> None:
    lent = _row("lent", kind="book", status="lent", lent_to="Aki", lent_at=CREATED)
    odd = _row("odd", release="9999-12", attrs={"payment_due": "2027-03-10", field: day})
    odd2 = _row("odd2", release="0001-01-01", attrs={field: day})
    _add(library_session, lent, odd, odd2)
    result = _at(library_session, "2027-06-01")
    assert any(a.id == "library-lent-lent" for a in result.attention)
