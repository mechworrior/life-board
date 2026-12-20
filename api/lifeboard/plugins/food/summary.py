"""What the stored meals say: summary() and entries()."""

from datetime import datetime, time, timedelta
from itertools import islice

from sqlmodel import col, select, tuple_

from lifeboard.core.days import day_of, wall_clock
from lifeboard.core.plugin import (
    AttentionItem,
    Ctx,
    DateRange,
    EntriesPage,
    EntriesQuery,
    Entry,
    Summary,
)
from lifeboard.plugins.food.models import FoodGoal, FoodMeal, FoodSettings, goal_on

DAYS = range(-6, 2)  # from 6 days ago to tomorrow


async def summary(ctx: Ctx, range: DateRange) -> Summary:
    """Several days, tomorrow included: the device picks its own "today" from them, so an old
    answer never shows yesterday as today. `today` is the one at the stored UTC offset, in UTC
    until there are settings."""
    settings = ctx.session.get(FoodSettings, 1)
    clock = wall_clock(range.end, settings.utc_offset_minutes if settings else 0)
    today = day_of(clock)
    days = [today + timedelta(days=n) for n in DAYS]
    meals = list(
        ctx.session.exec(
            select(FoodMeal).where(
                col(FoodMeal.deleted_at).is_(None),
                FoodMeal.day >= days[0],
                FoodMeal.day <= days[-1],
            )
        )
    )
    goals = list(ctx.session.exec(select(FoodGoal)))
    metrics = {
        "today": today.isoformat(),
        "days": [
            {
                "day": day.isoformat(),
                "kcal": sum(m.kcal for m in meals if m.day == day),
                "goal_kcal": goal_on(goals, day),
                "meals": sum(m.day == day for m in meals),
            }
            for day in days
        ],
    }
    attention: list[AttentionItem] = []
    if settings and settings.dinner_from:
        # The day goes on until 04:00, so this holds after midnight too.
        due = datetime.combine(today, time.fromisoformat(settings.dinner_from))
        if clock >= due and not any(m.day == today and m.slot == "dinner" for m in meals):
            attention.append(
                AttentionItem(
                    id=f"food-dinner-{today.isoformat()}",
                    title="Log dinner",
                    action="quick",
                    quick_action="log-meal",
                )
            )
    return Summary(metrics=metrics, attention=attention)


async def entries(ctx: Ctx, query: EntriesQuery) -> EntriesPage:
    """Meals that are not deleted, newest first by when they were logged: an edit moves none."""
    created_at, id = col(FoodMeal.created_at), col(FoodMeal.id)
    stmt = select(FoodMeal).where(col(FoodMeal.deleted_at).is_(None))
    if query.start is not None:
        stmt = stmt.where(created_at >= query.start)
    if query.end is not None:
        stmt = stmt.where(created_at <= query.end)
    if query.after is not None:
        stmt = stmt.where(tuple_(created_at, id) < (query.after.timestamp, query.after.id))
    stmt = stmt.order_by(created_at.desc(), id.desc())
    q = (query.q or "").strip().casefold()
    # Filtered here: SQLite's LIKE ignores case for ASCII only, and stops at a NUL.
    found = (m for m in ctx.session.exec(stmt) if q in (m.name or "").casefold() or q in m.slot)
    page = list(islice(found, query.limit + 1))
    return EntriesPage(
        entries=[_entry(m) for m in page[: query.limit]], more=len(page) > query.limit
    )


def _entry(meal: FoodMeal) -> Entry:
    return Entry(
        id=meal.id,
        title=meal.name or meal.slot.capitalize(),
        detail=f"{meal.kcal} kcal",
        timestamp=meal.created_at,
        data={"day": meal.day.isoformat(), "slot": meal.slot, "kcal": meal.kcal},
    )
