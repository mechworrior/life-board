"""core/days.py. The device's half has the same cases in web/shell/src/offline/days.test.ts."""

from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter, ValidationError

from lifeboard.core.days import Day, day_of, goal_for, wall_clock


def test_a_day_runs_from_four_to_four() -> None:
    assert day_of(datetime(2026, 1, 1, 3, 59, 59)) == date(2025, 12, 31)
    assert day_of(datetime(2026, 1, 1, 4)) == date(2026, 1, 1)


def test_the_wall_clock_follows_the_offset() -> None:
    at = datetime(2026, 12, 20, 19, 30, tzinfo=UTC)
    assert wall_clock(at, 540) == datetime(2026, 12, 21, 4, 30)
    assert wall_clock(at.astimezone(timezone(timedelta(hours=-5))), -210) == datetime(
        2026, 12, 20, 16, 0
    )


@pytest.mark.parametrize("at", [datetime.min, datetime.max])
@pytest.mark.parametrize("offset", [-720, 840])
def test_any_time_leaves_room_to_count_days(at, offset) -> None:
    day = day_of(wall_clock(at.replace(tzinfo=UTC), offset))
    assert day - timedelta(days=60) < day < day + timedelta(days=60)


def test_a_day_outside_this_century_is_refused() -> None:
    parse = TypeAdapter(Day).validate_python
    assert parse("2026-12-20") == date(2026, 12, 20)
    for bad in ("0206-12-20", "1999-12-31", "2100-01-01", "2026-02-30"):
        with pytest.raises(ValidationError):
            parse(bad)


def test_a_day_has_the_latest_goal_that_had_started() -> None:
    def goal(id: str, from_day: int, updated: int) -> SimpleNamespace:
        at = datetime(2026, 12, updated, tzinfo=UTC)
        return SimpleNamespace(id=id, from_day=date(2026, 12, from_day), updated_at=at)

    goals = [goal("second try", 10, 12), goal("old", 1, 20), goal("first try", 10, 11)]
    found = [goal_for(goals, date(2026, 12, day)) for day in (9, 10, 31)]
    assert [g and g.id for g in found] == ["old", "second try", "second try"]
    assert goal_for(goals, date(2026, 11, 30)) is None
