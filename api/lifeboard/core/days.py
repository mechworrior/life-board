"""Which calendar day something belongs to, for plugins that log things by day
(docs/plugins/food-and-fitness.md, section 1). web/api-client/src/days.ts does it on the device."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Protocol

from pydantic import AfterValidator, Field

DAY_STARTS = timedelta(hours=4)  # a day runs from 04:00 to 04:00

_FIRST, _LAST = date(2000, 1, 1), date(2099, 12, 31)


def _plausible(value: date) -> date:
    if not _FIRST <= value <= _LAST:  # a typo such as the year 0206
        raise ValueError("must be a day from 2000 to 2099")
    return value


# Input types: the day of an entry, as the device worked it out, and a device's UTC offset.
Day = Annotated[date, AfterValidator(_plausible)]
UtcOffset = Annotated[int, Field(ge=-12 * 60, le=14 * 60)]  # minutes


def wall_clock(at: datetime, offset_minutes: int) -> datetime:
    """What a clock at this UTC offset shows, without a time zone. Clamped to the years a `Day`
    may have, so a caller can add and subtract days from any time the agent asks about."""
    earliest = datetime(_FIRST.year, 1, 1, tzinfo=UTC)
    latest = datetime(_LAST.year, 12, 31, tzinfo=UTC)
    clamped = min(max(at, earliest), latest).astimezone(UTC)
    return (clamped + timedelta(minutes=offset_minutes)).replace(tzinfo=None)


def day_of(clock: datetime) -> date:
    """The day that `clock`, a wall clock's time, belongs to."""
    return (clock - DAY_STARTS).date()


class Goal(Protocol):
    """A goal's row: it counts from a day on, until a later one starts."""

    id: str
    from_day: date
    updated_at: datetime


def goal_for[G: Goal](goals: Iterable[G], day: date) -> G | None:
    """The goal for a day: the latest one that had started by then, and of two from the same day
    the newer one. web/api-client/src/goals.ts does the same."""
    started = (g for g in goals if g.from_day <= day)
    return max(started, key=lambda g: (g.from_day, g.updated_at, g.id), default=None)
