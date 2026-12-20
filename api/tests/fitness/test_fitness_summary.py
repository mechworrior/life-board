"""summary() and entries(), at fixed times: the server's clock is never asked."""

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from lifeboard.core.db import get_summary_engine
from lifeboard.core.plugin import Ctx, DateRange, EntriesQuery, EntryPosition
from lifeboard.core.settings import get_settings
from lifeboard.plugins.fitness import plugin
from lifeboard.plugins.fitness.models import week_of

JST = timezone(timedelta(hours=9))
# The week of Monday 14 to Sunday 20 December 2026.
THIS_WEEK = "fitness-week-2026-12-14"


def jst(text: str) -> datetime:
    return datetime.fromisoformat(f"2026-{text}").replace(tzinfo=JST).astimezone(UTC)


SATURDAY = jst("12-19 12:00")


@pytest.fixture
def ask(fitness):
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


def titles(summary) -> list[str]:
    return [item.title for item in summary.attention]


def weeks(summary) -> dict[str, tuple[int, int | None]]:
    return {w["start"]: (w["done"], w["goal"]) for w in summary.metrics["weeks"]}


# ---- the reminder ----


@pytest.mark.parametrize(
    ("time", "expected"),
    [
        ("12-18 12:00", []),
        ("12-19 00:30", []),  # still Friday
        ("12-19 03:59:59", []),
        ("12-19 04:00", [THIS_WEEK]),
        ("12-20 23:59", [THIS_WEEK]),
        ("12-21 00:30", [THIS_WEEK]),  # still Sunday
        ("12-21 03:59:59", [THIS_WEEK]),
        ("12-21 04:00", []),
        ("12-26 04:00", ["fitness-week-2026-12-21"]),
    ],
)
def test_it_reminds_from_saturday_to_monday_at_four(fitness, ask, time, expected) -> None:
    fitness.settings()
    fitness.set_goal("2026-12-01", 3)
    fitness.log_workout(day="2026-12-14")
    fitness.log_workout(day="2026-12-16")
    assert reminders(ask(jst(time))) == expected


def test_the_third_workout_ends_it_and_deleting_that_brings_it_back(fitness, ask) -> None:
    fitness.settings()
    fitness.set_goal("2026-12-01", 3)
    fitness.log_workout(day="2026-12-13")  # last week's does not count
    fitness.log_workout(day="2026-12-14")
    fitness.log_workout(day="2026-12-14")  # two on one day are two
    (item,) = ask(SATURDAY).attention
    assert (item.title, item.action, item.quick_action) == (
        "1 workout left this week",
        "quick",
        "log-workout",
    )
    key = str(uuid.uuid4())
    fitness.log_workout(key, day="2026-12-20")
    assert reminders(ask(SATURDAY)) == []
    fitness.log_workout(key, 1, day="2026-12-20", deleted_at="2026-12-20T00:00:00Z")
    assert reminders(ask(SATURDAY)) == [THIS_WEEK]


def test_more_missing_workouts_are_counted(fitness, ask) -> None:
    fitness.settings()
    fitness.set_goal("2026-12-01", 3)
    assert titles(ask(SATURDAY)) == ["3 workouts left this week"]
    fitness.log_workout()
    assert titles(ask(SATURDAY)) == ["2 workouts left this week"]


def test_a_goal_lowered_raised_or_removed_changes_the_reminder(fitness, ask) -> None:
    fitness.settings()
    fitness.set_goal("2026-12-01", 3)
    fitness.log_workout()
    fitness.log_workout()
    fitness.set_goal("2026-12-19", 2, changed=1)
    assert reminders(ask(SATURDAY)) == []
    fitness.set_goal("2026-12-19", 4, changed=2)
    assert titles(ask(SATURDAY)) == ["2 workouts left this week"]
    fitness.set_goal("2026-12-19", None, changed=3)
    assert reminders(ask(SATURDAY)) == []


def test_the_stored_offset_decides_when_it_is_saturday(fitness, ask) -> None:
    fitness.settings(60)
    fitness.set_goal("2026-12-01", 3)
    assert reminders(ask(jst("12-19 11:59"))) == []  # 03:59 at UTC+1
    assert reminders(ask(jst("12-19 12:00"))) == [THIS_WEEK]
    assert reminders(ask(jst("12-21 11:59"))) == [THIS_WEEK]
    assert reminders(ask(jst("12-21 12:00"))) == []


def test_no_reminder_without_settings_or_a_goal(fitness, ask) -> None:
    fitness.settings()
    assert reminders(ask(SATURDAY)) == []


def test_no_reminder_before_there_are_settings(fitness, ask) -> None:
    fitness.set_goal("2026-12-01", 3)
    # Without settings the server goes by UTC, where this Saturday starts at 13:00 in Japan.
    assert ask(SATURDAY).metrics["today"] == "2026-12-18"
    saturday_everywhere = ask(jst("12-19 13:00"))
    assert saturday_everywhere.metrics["today"] == "2026-12-19"
    assert reminders(saturday_everywhere) == []


# ---- the weeks ----


def test_weeks_run_from_four_weeks_ago_to_the_next(fitness, ask) -> None:
    fitness.settings()
    fitness.set_goal("2026-11-30", 2)
    for day in ("11-15", "11-16", "12-14", "12-20", "12-20", "12-21", "12-27", "12-28"):
        fitness.log_workout(day=f"2026-{day}")
    fitness.log_workout(day="2026-12-15", deleted_at="2026-12-15T00:00:00Z")
    summary = ask(jst("12-21 00:30"))  # still Sunday
    assert summary.metrics["today"] == "2026-12-20"
    assert list(weeks(summary).items()) == [
        ("2026-11-16", (1, None)),
        ("2026-11-23", (0, None)),
        ("2026-11-30", (0, 2)),
        ("2026-12-07", (0, 2)),
        ("2026-12-14", (3, 2)),
        ("2026-12-21", (2, 2)),
    ]
    assert list(weeks(ask(jst("12-21 04:00"))))[-2:] == ["2026-12-21", "2026-12-28"]


def test_a_week_goes_on_over_new_year(fitness, ask) -> None:
    fitness.settings()
    fitness.set_goal("2026-12-01", 3)
    fitness.log_workout(day="2026-12-31")
    fitness.log_workout(day="2027-01-01")
    sunday = ask(datetime(2027, 1, 3, 12, tzinfo=JST))
    assert weeks(sunday)["2026-12-28"] == (2, 3)
    assert reminders(sunday) == ["fitness-week-2026-12-28"]
    assert list(weeks(sunday))[-1] == "2027-01-04"


@pytest.mark.parametrize(
    ("day", "monday"),
    [
        (date(2026, 12, 14), date(2026, 12, 14)),
        (date(2026, 12, 20), date(2026, 12, 14)),
        (date(2027, 1, 1), date(2026, 12, 28)),
        (date(2024, 3, 3), date(2024, 2, 26)),
        (date(2000, 1, 1), date(1999, 12, 27)),
    ],
)
def test_a_week_starts_on_monday(day, monday) -> None:
    assert week_of(day) == monday


def test_a_goal_changed_on_wednesday_counts_for_this_week_not_for_last_week(fitness, ask) -> None:
    fitness.settings()
    fitness.set_goal("2026-12-01", 2)
    before = weeks(ask(jst("12-16 12:00")))
    assert (before["2026-12-07"], before["2026-12-14"]) == ((0, 2), (0, 2))
    for changed, goal in enumerate((4, 1, None), start=1):  # raised, lowered, removed
        fitness.set_goal("2026-12-16", goal, changed)
        after = weeks(ask(jst("12-16 12:00")))
        assert after["2026-12-07"] == (0, 2)
        assert after["2026-12-14"] == (0, goal)
        assert after["2026-12-21"] == (0, goal)
    # A goal that starts on Monday leaves this week alone.
    fitness.set_goal("2026-12-21", 7, 9)
    after = weeks(ask(jst("12-16 12:00")))
    assert (after["2026-12-14"], after["2026-12-21"]) == ((0, None), (0, 7))


@pytest.mark.parametrize("year", [1, 2026, 9999])
def test_any_range_gets_an_answer_before_there_are_settings(ask, year) -> None:
    summary = ask(datetime(year, 12, 31, 23, 59, tzinfo=UTC))
    assert len(summary.metrics["weeks"]) == 6
    assert summary.attention == []


def test_the_app_serves_it(fitness) -> None:
    result = fitness.client.get("/api/summaries").json()["results"]["fitness"]
    assert result["status"] == "ok", result


# ---- entries ----


def test_entries_page_through_the_workouts_newest_first(fitness) -> None:
    def page(**query):
        with Session(get_summary_engine()) as session:
            ctx = Ctx(session=session, settings=get_settings())
            return asyncio.run(plugin.entries(ctx, EntriesQuery(**{"limit": 10} | query)))

    for n, kind in enumerate(["Run", None, "ÉTIREMENTS", "Gone"]):
        fitness.log_workout(
            kind=kind,
            minutes=30 if kind else None,
            note="Along the River" if kind == "Run" else None,
            created_at=f"2026-01-02T0{n}:00:00Z",
            deleted_at="2026-01-03T00:00:00Z" if kind == "Gone" else None,
        )

    def found(**query) -> list[str]:
        return [e.title for e in page(**query).entries]

    everything = page()
    assert [(e.title, e.detail) for e in everything.entries] == [
        ("ÉTIREMENTS", "30 min"),
        ("Workout", None),
        ("Run", "30 min"),
    ]
    assert everything.entries[-1].data == {
        "day": "2026-12-15",
        "kind": "Run",
        "minutes": 30,
        "note": "Along the River",
    }

    first = page(limit=2)
    last = first.entries[-1]
    rest = page(limit=2, after=EntryPosition(timestamp=last.timestamp, id=last.id))
    assert [first.more, [e.title for e in rest.entries], rest.more] == [True, ["Run"], False]

    assert found(q="étirements") == ["ÉTIREMENTS"]
    assert found(q="river") == ["Run"]
    assert found(q="workout") == ["Workout"]
    assert found(q="a\0") == []
    start, end = datetime(2026, 1, 2, 0, tzinfo=UTC), datetime(2026, 1, 2, 1, tzinfo=UTC)
    assert found(start=start, end=end) == ["Workout", "Run"]
    get_summary_engine().dispose()


def test_paging_neither_skips_nor_repeats_workouts_logged_at_the_same_moment(fitness) -> None:
    ids = sorted((fitness.log_workout()["id"] for _ in range(5)), reverse=True)
    seen: list[str] = []
    after = None
    with Session(get_summary_engine()) as session:
        ctx = Ctx(session=session, settings=get_settings())
        while len(seen) <= len(ids):
            page = asyncio.run(plugin.entries(ctx, EntriesQuery(limit=2, after=after)))
            seen += [e.id for e in page.entries]
            if not page.more:
                break
            last = page.entries[-1]
            after = EntryPosition(timestamp=last.timestamp, id=last.id)
    assert seen == ids
    get_summary_engine().dispose()
