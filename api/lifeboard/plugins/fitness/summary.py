"""What the stored workouts say: summary() and entries()."""

from datetime import timedelta

from sqlmodel import col, select

from lifeboard.core.days import day_of, wall_clock
from lifeboard.core.entries import entries_page
from lifeboard.core.plugin import (
    AttentionItem,
    Ctx,
    DateRange,
    EntriesPage,
    EntriesQuery,
    Entry,
    Summary,
)
from lifeboard.plugins.fitness.models import (
    FitnessGoal,
    FitnessSettings,
    FitnessWorkout,
    week_goal,
    week_of,
)

WEEKS = range(-4, 2)  # from 4 weeks ago to next week
SATURDAY = 5  # date.weekday()


async def summary(ctx: Ctx, range: DateRange) -> Summary:
    """Several weeks, the next one included: the device picks its own "this week" from them, so an
    old answer never shows last week as this one. `today` is the one at the stored UTC offset, in
    UTC until there are settings."""
    settings = ctx.session.get(FitnessSettings, 1)
    today = day_of(wall_clock(range.end, settings.utc_offset_minutes if settings else 0))
    this_week = week_of(today)
    starts = [this_week + timedelta(weeks=n) for n in WEEKS]
    days = ctx.session.exec(
        select(FitnessWorkout.day).where(
            col(FitnessWorkout.deleted_at).is_(None),
            FitnessWorkout.day >= starts[0],
            FitnessWorkout.day < starts[-1] + timedelta(weeks=1),
        )
    )
    workout_weeks = [week_of(day) for day in days]
    goals = list(ctx.session.exec(select(FitnessGoal)))
    weeks = {start: (workout_weeks.count(start), week_goal(goals, start)) for start in starts}
    metrics = {
        "today": today.isoformat(),
        "weeks": [
            {"start": start.isoformat(), "done": done, "goal": goal}
            for start, (done, goal) in weeks.items()
        ],
    }
    attention: list[AttentionItem] = []
    done, goal = weeks[this_week]
    if settings and goal is not None and done < goal and today.weekday() >= SATURDAY:
        left = goal - done
        attention.append(
            AttentionItem(
                id=f"fitness-week-{this_week.isoformat()}",
                title=f"{left} workout{'' if left == 1 else 's'} left this week",
                action="quick",
                quick_action="log-workout",
            )
        )
    return Summary(metrics=metrics, attention=attention)


async def entries(ctx: Ctx, query: EntriesQuery) -> EntriesPage:
    """Workouts, newest first by when they were logged."""
    return entries_page(ctx.session, FitnessWorkout, query, lambda w: [_title(w), w.note], _entry)


def _title(workout: FitnessWorkout) -> str:
    return workout.kind or "Workout"


def _entry(workout: FitnessWorkout) -> Entry:
    return Entry(
        id=workout.id,
        title=_title(workout),
        detail=f"{workout.minutes} min" if workout.minutes else None,
        timestamp=workout.created_at,
        data={
            "day": workout.day.isoformat(),
            "kind": workout.kind,
            "minutes": workout.minutes,
            "note": workout.note,
        },
    )
