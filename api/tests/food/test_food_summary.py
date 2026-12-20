"""summary() and entries(), at fixed times: the server's clock is never asked."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from lifeboard.core.db import get_summary_engine
from lifeboard.core.plugin import Ctx, DateRange, EntriesQuery, EntryPosition
from lifeboard.core.settings import get_settings
from lifeboard.plugins.food import plugin

JST = timezone(timedelta(hours=9))
DINNER = "food-dinner-2026-12-20"


def jst(text: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-{text}").replace(tzinfo=JST).astimezone(UTC)


@pytest.fixture
def ask(food):
    """summary() as it is at a time, on the read-only session the app gives it."""

    def at(end: datetime):
        with Session(get_summary_engine()) as session:
            window = DateRange(start=end - timedelta(days=1), end=end)
            ctx = Ctx(session=session, settings=get_settings())
            return asyncio.run(plugin.summary(ctx, window))

    yield at
    get_summary_engine().dispose()


def reminders(summary) -> list[str]:
    return [item.id for item in summary.attention]


# ---- the reminder ----


@pytest.mark.parametrize(
    ("time", "expected"),
    [
        ("20 19:59:59", []),
        ("20 20:00", [DINNER]),
        ("20 23:59", [DINNER]),
        ("21 00:30", [DINNER]),  # still the evening of the 20th
        ("21 03:59:59", [DINNER]),
        ("21 04:00", []),
        ("21 19:59", []),
        ("21 20:00", ["food-dinner-2026-12-21"]),
    ],
)
def test_log_dinner_shows_from_the_set_time_until_four(food, ask, time, expected) -> None:
    food.settings("20:00", 540)
    food.log_meal(slot="lunch")
    assert reminders(ask(jst(time))) == expected


def test_log_dinner_opens_the_sheet(food, ask) -> None:
    food.settings()
    (item,) = ask(jst("20 20:00")).attention
    assert (item.title, item.action, item.quick_action) == ("Log dinner", "quick", "log-meal")


def test_log_dinner_goes_with_a_dinner_and_comes_back_when_it_is_deleted(food, ask) -> None:
    food.settings()
    evening = jst("20 21:00")
    food.log_meal(slot="dinner", day="2026-12-19")  # yesterday's does not count
    assert reminders(ask(evening)) == [DINNER]
    key = str(uuid.uuid4())
    skipped = {"slot": "dinner", "kcal": 0, "name": "Skipped"}
    food.log_meal(key, **skipped)
    assert reminders(ask(evening)) == []
    food.log_meal(key, 1, **skipped, deleted_at="2026-12-20T12:00:00Z")
    assert reminders(ask(evening)) == [DINNER]


def test_the_stored_offset_decides_when_it_is_evening(food, ask) -> None:
    food.settings("20:00", 60)
    assert reminders(ask(jst("20 20:00"))) == []  # 12:00 at UTC+1
    assert reminders(ask(jst("21 03:59"))) == []  # 19:59
    assert reminders(ask(jst("21 04:00"))) == [DINNER]
    food.settings("20:00", -210, minutes=1)  # 04:00 in Japan is 15:30 there
    assert ask(jst("21 04:00")).metrics["today"] == "2026-12-20"


def test_no_reminder_without_settings_or_with_an_empty_time(food, ask) -> None:
    assert reminders(ask(jst("20 23:00"))) == []
    food.settings(None)
    assert reminders(ask(jst("20 23:00"))) == []


# ---- the days ----


def test_days_run_from_six_days_ago_to_tomorrow(food, ask) -> None:
    food.settings()
    food.set_goal("2026-12-19", 2000)
    food.log_meal(day="2026-12-20", kcal=500)
    food.log_meal(day="2026-12-20", kcal=950)
    food.log_meal(day="2026-12-20", kcal=9000, deleted_at="2026-12-20T00:00:00Z")
    food.log_meal(day="2026-12-13", kcal=100)
    food.log_meal(day="2026-12-14", kcal=200)
    metrics = ask(jst("21 03:00")).metrics
    assert metrics["today"] == "2026-12-20"
    days = {d["day"]: (d["kcal"], d["goal_kcal"], d["meals"]) for d in metrics["days"]}
    assert list(days) == [f"2026-12-{n}" for n in range(14, 22)]
    assert days["2026-12-14"] == (200, None, 1)
    assert days["2026-12-19"] == (0, 2000, 0)
    assert days["2026-12-20"] == (1450, 2000, 2)


def test_a_new_goal_leaves_yesterday_as_it_was(food, ask) -> None:
    food.settings()
    food.set_goal("2026-12-01", 2000)
    food.set_goal("2026-12-20", 1800, minutes=1)
    food.set_goal("2026-12-20", 1900, minutes=3)  # a second try on the same day wins
    food.set_goal("2026-12-20", 1700, minutes=2)  # and one that arrives late does not

    def goals(time: str) -> dict[str, int | None]:
        return {d["day"]: d["goal_kcal"] for d in ask(jst(time)).metrics["days"]}

    sunday = goals("20 12:00")
    assert (sunday["2026-12-19"], sunday["2026-12-20"], sunday["2026-12-21"]) == (2000, 1900, 1900)
    food.set_goal("2026-12-21", None, minutes=4)
    monday = goals("21 12:00")
    assert (monday["2026-12-19"], monday["2026-12-20"], monday["2026-12-21"]) == (2000, 1900, None)


@pytest.mark.parametrize("year", [1, 2026, 9999])
def test_any_range_gets_an_answer_before_there_are_settings(ask, year) -> None:
    summary = ask(datetime(year, 12, 31, 23, 59, tzinfo=UTC))
    assert len(summary.metrics["days"]) == 8
    assert summary.attention == []


def test_the_app_serves_it(food) -> None:
    result = food.client.get("/api/summaries").json()["results"]["food"]
    assert result["status"] == "ok", result


# ---- entries ----


@pytest.fixture
def page(food):
    def get(**query):
        with Session(get_summary_engine()) as session:
            ctx = Ctx(session=session, settings=get_settings())
            return asyncio.run(plugin.entries(ctx, EntriesQuery(**{"limit": 10} | query)))

    yield get
    get_summary_engine().dispose()


def test_paging_skips_no_meal_logged_at_the_same_moment(food, page) -> None:
    ids = {food.log_meal()["id"] for _ in range(3)}
    first = page(limit=2)
    last = first.entries[-1]
    rest = page(limit=2, after=EntryPosition(timestamp=last.timestamp, id=last.id))
    assert {e.id for e in first.entries + rest.entries} == ids


def test_entries_page_through_the_meals_newest_first(food, page) -> None:
    for n, name in enumerate(["Ramen", None, "ÉCLAIR", "Gone"]):
        food.log_meal(
            name=name,
            slot="snack" if name else "dinner",
            created_at=f"2026-01-02T0{n}:00:00Z",
            deleted_at="2026-01-03T00:00:00Z" if name == "Gone" else None,
        )
    everything = page()
    assert [e.title for e in everything.entries] == ["ÉCLAIR", "Dinner", "Ramen"]
    assert everything.entries[0].data == {"day": "2026-12-20", "slot": "snack", "kcal": 500}

    first = page(limit=2)
    last = first.entries[-1]
    rest = page(limit=2, after=EntryPosition(timestamp=last.timestamp, id=last.id))
    assert [first.more, [e.title for e in rest.entries], rest.more] == [True, ["Ramen"], False]

    assert [e.title for e in page(q="éclair").entries] == ["ÉCLAIR"]
    assert [e.title for e in page(q="dinner").entries] == ["Dinner"]
    assert page(q="a\0").entries == []
    start, end = datetime(2026, 1, 2, 0, tzinfo=UTC), datetime(2026, 1, 2, 1, tzinfo=UTC)
    assert [e.title for e in page(start=start, end=end).entries] == ["Dinner", "Ramen"]
