"""core/days.py. The device's half has the same cases in web/shell/src/offline/days.test.ts."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from lifeboard.core.days import Day, day_of, wall_clock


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
