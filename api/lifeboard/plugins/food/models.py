"""Food tables and API schemas."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import String
from sqlmodel import Field as Column
from sqlmodel import SQLModel

from lifeboard.core.days import Day, UtcOffset
from lifeboard.core.writes import RowBody, UtcDatetime

Slot = Literal["breakfast", "lunch", "dinner", "snack"]

MAX_KCAL = 20_000
MAX_NAME = 200


class FoodMeal(SQLModel, table=True):
    """One meal. It copies a favourite's name and kcal, so changing that changes no old meal."""

    __tablename__ = "food_meals"

    id: str = Column(primary_key=True)
    day: date = Column(index=True)
    slot: Slot = Column(sa_type=String)
    name: str | None = None
    kcal: int
    created_at: datetime
    updated_at: datetime
    received_at: datetime
    deleted_at: datetime | None = None


class FoodFavourite(SQLModel, table=True):
    __tablename__ = "food_favourites"

    id: str = Column(primary_key=True)
    name: str
    kcal: int
    created_at: datetime
    updated_at: datetime
    received_at: datetime
    deleted_at: datetime | None = None


class FoodGoal(SQLModel, table=True):
    """The daily goal from a day on. Without kcal: no goal from that day on."""

    __tablename__ = "food_goals"

    id: str = Column(primary_key=True)
    from_day: date
    kcal: int | None = None
    created_at: datetime
    updated_at: datetime
    received_at: datetime


class FoodSettings(SQLModel, table=True):
    """Single row (id 1). Missing until the first visit to the page."""

    __tablename__ = "food_settings"

    id: int = Column(default=1, primary_key=True)
    dinner_from: str | None = None  # HH:MM; None: no reminder
    utc_offset_minutes: int
    updated_at: datetime


def goal_on(goals: list[FoodGoal], day: date) -> int | None:
    """The goal for a day: the latest one that had started by then. web/plugins/food/src/lib.ts
    does the same."""
    started = [g for g in goals if g.from_day <= day]
    if not started:
        return None
    return max(started, key=lambda g: (g.from_day, g.updated_at, g.id)).kcal


# ---- API ----

Kcal = Annotated[int, Field(ge=0, le=MAX_KCAL)]
_Text = StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME)
Name = Annotated[str, _Text]


class FoodMealIn(RowBody):
    """Body of PUT /meals/{id}."""

    day: Day
    slot: Slot
    name: Name | None = None
    kcal: Kcal
    deleted_at: UtcDatetime | None = None


class FoodMealOut(BaseModel):
    id: str
    day: date
    slot: Slot
    name: str | None
    kcal: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class FoodFavouriteIn(RowBody):
    """Body of PUT /favourites/{id}."""

    name: Name
    kcal: Kcal
    deleted_at: UtcDatetime | None = None


class FoodFavouriteOut(BaseModel):
    id: str
    name: str
    kcal: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class FoodGoalIn(RowBody):
    """Body of PUT /goals/{id}."""

    from_day: Day
    kcal: Annotated[int, Field(ge=1, le=MAX_KCAL)] | None  # null: no goal from this day on


class FoodGoalOut(BaseModel):
    id: str
    from_day: date
    kcal: int | None
    updated_at: datetime


class FoodSettingsIn(BaseModel):
    """Body of PUT /settings."""

    # 16:00 to 23:59, when the form's clock chooses dinner. Null: no reminder.
    dinner_from: Annotated[str, Field(pattern=r"^(1[6-9]|2[0-3]):[0-5][0-9]$")] | None = None
    utc_offset_minutes: UtcOffset
    updated_at: UtcDatetime


class FoodSettingsOut(BaseModel):
    dinner_from: str | None
    utc_offset_minutes: int
    updated_at: datetime


class FoodLog(BaseModel):
    """What the page, the form and the offline copy need; nothing in it is deleted."""

    start: date
    end: date
    meals: list[FoodMealOut]  # of the days from start to end
    favourites: list[FoodFavouriteOut]  # by name
    goals: list[FoodGoalOut]  # all, the first to start first
    settings: FoodSettingsOut | None
