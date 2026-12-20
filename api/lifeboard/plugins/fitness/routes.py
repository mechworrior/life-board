"""Fitness HTTP routes; mounted by the registry under /api/fitness."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, SQLModel, col, select

from lifeboard.core.days import Day
from lifeboard.core.db import get_session
from lifeboard.core.plugin import SyncHandler
from lifeboard.core.writes import put_row, write_transaction
from lifeboard.plugins.fitness.models import (
    FitnessGoal,
    FitnessGoalIn,
    FitnessGoalOut,
    FitnessLog,
    FitnessSettings,
    FitnessSettingsIn,
    FitnessSettingsOut,
    FitnessWorkout,
    FitnessWorkoutIn,
    FitnessWorkoutOut,
)

router = APIRouter()

SessionDep = Annotated[Session, Depends(get_session)]


def _out[Out: BaseModel](model: type[Out], row: SQLModel) -> Out:
    return model.model_validate(row, from_attributes=True)


@router.get("/log", response_model=FitnessLog)
def get_log(start: Day, end: Day, session: SessionDep) -> FitnessLog:
    """The workouts of the days from start to end, with all goals and the settings."""
    workouts = (
        select(FitnessWorkout)
        .where(
            col(FitnessWorkout.deleted_at).is_(None),
            FitnessWorkout.day >= start,
            FitnessWorkout.day <= end,
        )
        .order_by(col(FitnessWorkout.day), col(FitnessWorkout.created_at), col(FitnessWorkout.id))
    )
    goals = select(FitnessGoal).order_by(col(FitnessGoal.from_day), col(FitnessGoal.updated_at))
    settings = session.get(FitnessSettings, 1)
    return FitnessLog(
        start=start,
        end=end,
        workouts=[_out(FitnessWorkoutOut, w) for w in session.exec(workouts)],
        goals=[_out(FitnessGoalOut, g) for g in session.exec(goals)],
        settings=_out(FitnessSettingsOut, settings) if settings else None,
    )


@router.get("/workouts/{workout_id}", response_model=FitnessWorkoutOut)
def get_workout(workout_id: UUID, session: SessionDep) -> FitnessWorkoutOut:
    """One workout, deleted or not."""
    row = session.get(FitnessWorkout, str(workout_id))
    if row is None:
        raise HTTPException(status_code=404, detail="not found")
    return _out(FitnessWorkoutOut, row)


@router.put("/workouts/{workout_id}", response_model=FitnessWorkoutOut)
def put_workout(workout_id: UUID, body: FitnessWorkoutIn, session: SessionDep) -> FitnessWorkoutOut:
    """Idempotent last-write-wins upsert of one workout."""
    with write_transaction(session):
        return _out(FitnessWorkoutOut, put_row(session, FitnessWorkout, workout_id, body))


@router.put("/goals/{goal_id}", response_model=FitnessGoalOut)
def put_goal(goal_id: UUID, body: FitnessGoalIn, session: SessionDep) -> FitnessGoalOut:
    """Store a goal that counts from the week of a day on. Earlier weeks keep the one they had."""
    with write_transaction(session):
        return _out(FitnessGoalOut, put_row(session, FitnessGoal, goal_id, body))


@router.put("/settings", response_model=FitnessSettingsOut)
def put_settings(body: FitnessSettingsIn, session: SessionDep) -> FitnessSettingsOut:
    """Last-write-wins replacement of the settings."""
    with write_transaction(session):
        row = session.get(FitnessSettings, 1)
        if row is None or body.updated_at > row.updated_at:
            row = session.merge(FitnessSettings(id=1, **body.model_dump()))
            session.flush()
        return _out(FitnessSettingsOut, row)


def _sync_workout(session: Session, id: UUID, body: FitnessWorkoutIn) -> bool:
    return put_workout(id, body, session).updated_at == body.updated_at


SYNC = [SyncHandler("workouts", FitnessWorkoutIn, _sync_workout)]
