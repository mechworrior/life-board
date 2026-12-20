"""Fitness tables and API schemas."""

from datetime import date, datetime, timedelta
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints
from sqlmodel import Field as Column
from sqlmodel import SQLModel

from lifeboard.core.days import Day, UtcOffset, goal_for
from lifeboard.core.writes import RowBody, UtcDatetime

MAX_MINUTES = 24 * 60
MAX_PER_WEEK = 14
MAX_KIND = 100
MAX_NOTE = 1000


class FitnessWorkout(SQLModel, table=True):
    """One workout. Two on one day count as two."""

    __tablename__ = "fitness_workouts"

    id: str = Column(primary_key=True)
    day: date = Column(index=True)
    kind: str | None = None
    minutes: int | None = None
    note: str | None = None
    created_at: datetime
    updated_at: datetime
    received_at: datetime
    deleted_at: datetime | None = None


class FitnessGoal(SQLModel, table=True):
    """The weekly goal from a day on. Without per_week: no goal from that day on."""

    __tablename__ = "fitness_goals"

    id: str = Column(primary_key=True)
    from_day: date
    per_week: int | None = None
    created_at: datetime
    updated_at: datetime
    received_at: datetime


class FitnessSettings(SQLModel, table=True):
    """Single row (id 1). Missing until the first visit to the page."""

    __tablename__ = "fitness_settings"

    id: int = Column(default=1, primary_key=True)
    utc_offset_minutes: int
    updated_at: datetime


def week_of(day: date) -> date:
    """The Monday of a day's week. weekOf in web/plugins/fitness/src/lib.ts does the same."""
    return day - timedelta(days=day.weekday())


def week_goal(goals: list[FitnessGoal], monday: date) -> int | None:
    """A week's goal is the one valid on its Sunday, so a change counts for the week it is made
    in, and no earlier one."""
    goal = goal_for(goals, monday + timedelta(days=6))
    return goal.per_week if goal else None


# ---- API ----

Kind = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_KIND)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NOTE)]


class FitnessWorkoutIn(RowBody):
    """Body of PUT /workouts/{id}."""

    day: Day
    kind: Kind | None = None
    minutes: Annotated[int, Field(ge=1, le=MAX_MINUTES)] | None = None
    note: Note | None = None
    deleted_at: UtcDatetime | None = None


class FitnessWorkoutOut(BaseModel):
    id: str
    day: date
    kind: str | None
    minutes: int | None
    note: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class FitnessGoalIn(RowBody):
    """Body of PUT /goals/{id}."""

    from_day: Day
    # Null: no goal from this day on.
    per_week: Annotated[int, Field(ge=1, le=MAX_PER_WEEK)] | None


class FitnessGoalOut(BaseModel):
    id: str
    from_day: date
    per_week: int | None
    updated_at: datetime


class FitnessSettingsIn(BaseModel):
    """Body of PUT /settings."""

    utc_offset_minutes: UtcOffset
    updated_at: UtcDatetime


class FitnessSettingsOut(BaseModel):
    utc_offset_minutes: int
    updated_at: datetime


class FitnessLog(BaseModel):
    """What the page, the form and the offline copy need; nothing in it is deleted."""

    start: date
    end: date
    workouts: list[FitnessWorkoutOut]  # of the days from start to end
    goals: list[FitnessGoalOut]  # all, the first to start first
    settings: FitnessSettingsOut | None
