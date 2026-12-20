"""Food HTTP routes; mounted by the registry under /api/food."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, SQLModel, col, select

from lifeboard.core.days import Day
from lifeboard.core.db import get_session
from lifeboard.core.plugin import SyncHandler
from lifeboard.core.writes import RowBody, put_row, write_transaction
from lifeboard.plugins.food.models import (
    FoodFavourite,
    FoodFavouriteIn,
    FoodFavouriteOut,
    FoodGoal,
    FoodGoalIn,
    FoodGoalOut,
    FoodLog,
    FoodMeal,
    FoodMealIn,
    FoodMealOut,
    FoodSettings,
    FoodSettingsIn,
    FoodSettingsOut,
)

router = APIRouter()

SessionDep = Annotated[Session, Depends(get_session)]


def _out[Out: BaseModel](model: type[Out], row: SQLModel) -> Out:
    return model.model_validate(row, from_attributes=True)


def _get[Out: BaseModel](session: Session, table: type[SQLModel], id: UUID, out: type[Out]) -> Out:
    row = session.get(table, str(id))
    if row is None:
        raise HTTPException(status_code=404, detail="not found")
    return _out(out, row)


def _put[Out: BaseModel](
    session: Session, table: type[SQLModel], id: UUID, body: RowBody, out: type[Out]
) -> Out:
    with write_transaction(session):
        return _out(out, put_row(session, table, id, body))


@router.get("/log", response_model=FoodLog)
def get_log(start: Day, end: Day, session: SessionDep) -> FoodLog:
    """The meals of the days from start to end, with all favourites, all goals and the settings."""
    meals = (
        select(FoodMeal)
        .where(col(FoodMeal.deleted_at).is_(None), FoodMeal.day >= start, FoodMeal.day <= end)
        .order_by(col(FoodMeal.day), col(FoodMeal.created_at), col(FoodMeal.id))
    )
    favourites = select(FoodFavourite).where(col(FoodFavourite.deleted_at).is_(None))
    goals = select(FoodGoal).order_by(col(FoodGoal.from_day), col(FoodGoal.updated_at))
    settings = session.get(FoodSettings, 1)
    return FoodLog(
        start=start,
        end=end,
        meals=[_out(FoodMealOut, m) for m in session.exec(meals)],
        favourites=sorted(
            (_out(FoodFavouriteOut, f) for f in session.exec(favourites)),
            key=lambda f: (f.name.casefold(), f.id),
        ),
        goals=[_out(FoodGoalOut, g) for g in session.exec(goals)],
        settings=_out(FoodSettingsOut, settings) if settings else None,
    )


@router.get("/meals/{meal_id}", response_model=FoodMealOut)
def get_meal(meal_id: UUID, session: SessionDep) -> FoodMealOut:
    """One meal, deleted or not."""
    return _get(session, FoodMeal, meal_id, FoodMealOut)


@router.put("/meals/{meal_id}", response_model=FoodMealOut)
def put_meal(meal_id: UUID, body: FoodMealIn, session: SessionDep) -> FoodMealOut:
    """Idempotent last-write-wins upsert of one meal."""
    return _put(session, FoodMeal, meal_id, body, FoodMealOut)


@router.get("/favourites/{favourite_id}", response_model=FoodFavouriteOut)
def get_favourite(favourite_id: UUID, session: SessionDep) -> FoodFavouriteOut:
    """One favourite, deleted or not."""
    return _get(session, FoodFavourite, favourite_id, FoodFavouriteOut)


@router.put("/favourites/{favourite_id}", response_model=FoodFavouriteOut)
def put_favourite(
    favourite_id: UUID, body: FoodFavouriteIn, session: SessionDep
) -> FoodFavouriteOut:
    """Idempotent last-write-wins upsert of one favourite."""
    return _put(session, FoodFavourite, favourite_id, body, FoodFavouriteOut)


@router.put("/goals/{goal_id}", response_model=FoodGoalOut)
def put_goal(goal_id: UUID, body: FoodGoalIn, session: SessionDep) -> FoodGoalOut:
    """Store a goal that counts from a day on. Earlier days keep the goal they had."""
    return _put(session, FoodGoal, goal_id, body, FoodGoalOut)


@router.put("/settings", response_model=FoodSettingsOut)
def put_settings(body: FoodSettingsIn, session: SessionDep) -> FoodSettingsOut:
    """Last-write-wins replacement of the settings."""
    with write_transaction(session):
        row = session.get(FoodSettings, 1)
        if row is None or body.updated_at > row.updated_at:
            row = session.merge(FoodSettings(id=1, **body.model_dump()))
            session.flush()
        return _out(FoodSettingsOut, row)


def _sync_meal(session: Session, id: UUID, body: FoodMealIn) -> bool:
    return put_meal(id, body, session).updated_at == body.updated_at


def _sync_favourite(session: Session, id: UUID, body: FoodFavouriteIn) -> bool:
    return put_favourite(id, body, session).updated_at == body.updated_at


SYNC = [
    SyncHandler("meals", FoodMealIn, _sync_meal),
    SyncHandler("favourites", FoodFavouriteIn, _sync_favourite),
]
