"""Fitness's routes and sync handler: repeats, older writes, deletes, two writers, bad input."""

import uuid

import pytest
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.main import create_app
from lifeboard.plugins.fitness.models import FitnessGoalIn, FitnessSettingsIn, FitnessWorkoutIn
from lifeboard.plugins.fitness.routes import put_goal, put_settings, put_workout
from tests.clients import anon_client
from tests.fitness.conftest import T0, body, workout
from tests.library.conftest import rival_after_read

KEY = "11111111-2222-4333-8444-555555555555"


def test_every_route_needs_a_session(fitness_session) -> None:
    client = anon_client(create_app())
    log = client.get("/api/fitness/log", params={"start": "2026-12-14", "end": "2026-12-20"})
    assert log.status_code == 401
    assert client.put(f"/api/fitness/workouts/{KEY}", json=workout()).status_code == 401


def test_the_same_write_twice_is_one_row(fitness) -> None:
    fields = {"kind": " Run ", "minutes": 30, "note": " Along the river "}
    first = fitness.log_workout(KEY, **fields)
    assert first == fitness.log_workout(KEY, **fields)
    assert (first["day"], first["kind"], first["minutes"], first["note"]) == (
        "2026-12-15",
        "Run",
        30,
        "Along the river",
    )
    assert fitness.log()["workouts"] == [first]


def test_a_day_is_enough_and_two_on_one_day_are_two(fitness) -> None:
    for _ in range(2):
        row = fitness.log_workout()
        assert (row["kind"], row["minutes"], row["note"]) == (None, None, None)
    assert len(fitness.log()["workouts"]) == 2


def test_an_older_write_loses_and_a_newer_one_replaces_the_row(fitness) -> None:
    fitness.log_workout(KEY, 5, minutes=50, note="Hills")
    assert fitness.log_workout(KEY, 1, minutes=10)["minutes"] == 50
    edit = workout(9, day="2026-12-14", minutes=60) | {"created_at": "2026-02-02T00:00Z"}
    newer = fitness.put(f"workouts/{KEY}", edit)
    assert (newer["day"], newer["minutes"], newer["note"]) == ("2026-12-14", 60, None)
    # What the agent pages by stays where it was.
    assert newer["created_at"].startswith("2026-01-01T12:00")


def test_a_deleted_workout_leaves_the_log_but_can_be_read(fitness) -> None:
    fitness.log_workout(KEY)
    fitness.log_workout(KEY, 2, deleted_at=T0.isoformat())
    assert fitness.log()["workouts"] == []
    row = fitness.client.get(f"/api/fitness/workouts/{KEY}")
    assert row.status_code == 200 and row.json()["deleted_at"]
    assert fitness.client.get(f"/api/fitness/workouts/{uuid.uuid4()}").status_code == 404
    assert fitness.log_workout(KEY, 1)["deleted_at"]  # an older copy does not bring it back


def test_the_log_holds_the_asked_days_and_everything_the_form_needs(fitness) -> None:
    for day in ("2026-12-21", "2026-12-20", "2026-12-14", "2026-12-13"):
        fitness.log_workout(day=day)
    goals = [fitness.set_goal("2026-06-01", None), fitness.set_goal("2026-07-01", 3)]
    log = fitness.log("2026-12-14", "2026-12-20")
    assert [w["day"] for w in log["workouts"]] == ["2026-12-14", "2026-12-20"]
    assert (log["goals"], log["settings"]) == (goals, None)
    settings = fitness.settings(60)
    assert fitness.log()["settings"] == settings


def test_settings_are_one_row_and_the_newest_wins(fitness) -> None:
    fitness.settings(540, changed=5)
    assert fitness.settings(60, changed=1)["utc_offset_minutes"] == 540
    assert fitness.settings(60, changed=6)["utc_offset_minutes"] == 60
    assert fitness.log()["settings"]["utc_offset_minutes"] == 60


@pytest.mark.parametrize(
    ("path", "json"),
    [
        (f"workouts/{KEY}", body()),  # without a day
        (f"workouts/{KEY}", workout(day="0206-12-20")),
        (f"workouts/{KEY}", workout(day="2026-02-30")),
        (f"workouts/{KEY}", workout(minutes=0)),
        (f"workouts/{KEY}", workout(minutes=1441)),
        (f"workouts/{KEY}", workout(minutes=1.5)),
        (f"workouts/{KEY}", workout(kind="  ")),
        (f"workouts/{KEY}", workout(kind="x" * 101)),
        (f"workouts/{KEY}", workout(note="x" * 1001)),
        (f"goals/{KEY}", body(from_day="2026-12-14", per_week=0)),
        (f"goals/{KEY}", body(from_day="2026-12-14", per_week=15)),
        (f"goals/{KEY}", body(from_day="2026-12-14")),  # "no goal" must be said
        ("settings", {"utc_offset_minutes": 841, "updated_at": T0.isoformat()}),
        ("settings", {"utc_offset_minutes": -721, "updated_at": T0.isoformat()}),
    ],
)
def test_what_the_tables_should_not_hold_is_refused(fitness, path, json) -> None:
    fitness.put(path, json, status=422)


def test_the_limits_themselves_are_taken(fitness) -> None:
    for minutes in (1, 1440):
        fitness.log_workout(minutes=minutes, kind="x" * 100, note="y" * 1000)
    for per_week in (1, 14, None):
        fitness.set_goal("2026-12-14", per_week)


def test_a_queued_write_is_applied_once_and_refused_with_a_reason(fitness) -> None:
    def sync(body: dict) -> dict:
        operation = {"plugin": "fitness", "kind": "workouts", "id": KEY, "body": body}
        response = fitness.client.post("/api/sync", json={"operations": [operation]})
        return response.json()["results"][0]

    for _ in range(2):
        assert sync(workout(5))["status"] == "applied"
    assert sync(workout(1))["status"] == "kept"
    refused = sync(workout(9, minutes=9999))
    assert refused["status"] == "refused" and refused["detail"].startswith("minutes: ")
    assert len(fitness.log()["workouts"]) == 1


# ---- two writers ----

WRITES = {
    "minutes": lambda n, s: put_workout(
        uuid.UUID(KEY), FitnessWorkoutIn(**workout(n, minutes=n)), s
    ),
    "per_week": lambda n, s: put_goal(
        uuid.UUID(KEY), FitnessGoalIn(**body(n, from_day="2026-12-14", per_week=n)), s
    ),
    "utc_offset_minutes": lambda n, s: put_settings(
        FitnessSettingsIn(utc_offset_minutes=n, updated_at=body(n)["updated_at"]), s
    ),
}
TABLES = {
    "minutes": "fitness_workouts",
    "per_week": "fitness_goals",
    "utc_offset_minutes": "fitness_settings",
}


@pytest.mark.parametrize("column", WRITES)
@pytest.mark.parametrize("exists", [True, False], ids=["update", "first-put"])
@pytest.mark.parametrize(("mine", "theirs"), [(5, 10), (10, 5)], ids=["older", "newer"])
def test_of_two_writers_at_once_the_newer_one_wins(
    fitness_session, column, exists, mine, theirs
) -> None:
    put, table = WRITES[column], TABLES[column]
    if exists:
        put(1, fitness_session)
    with rival_after_read(table, lambda s: put(theirs, s)):
        put(mine, fitness_session)
    with Session(get_engine()) as session:
        stored = session.connection().exec_driver_sql(f"SELECT {column} FROM {table}").all()
    assert stored == [(10,)]


def test_of_two_writes_with_the_same_time_the_first_stays(fitness) -> None:
    fitness.log_workout(KEY, 5, minutes=20)
    assert fitness.log_workout(KEY, 5, minutes=40)["minutes"] == 20
    fitness.settings(60, changed=5)
    assert fitness.settings(540, changed=5)["utc_offset_minutes"] == 60
