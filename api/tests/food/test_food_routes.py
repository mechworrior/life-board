"""Food's routes and sync handlers: repeats, older writes, deletes, two writers, bad input."""

import uuid

import pytest
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.main import create_app
from lifeboard.plugins.food.models import FoodFavouriteIn, FoodGoalIn, FoodMealIn, FoodSettingsIn
from lifeboard.plugins.food.routes import put_favourite, put_goal, put_meal, put_settings
from tests.clients import anon_client
from tests.food.conftest import T0, body, meal
from tests.library.conftest import rival_after_read

KEY = "11111111-2222-4333-8444-555555555555"


def test_every_route_needs_a_session(food_session) -> None:
    client = anon_client(create_app())
    log = client.get("/api/food/log", params={"start": "2026-12-20", "end": "2026-12-20"})
    assert log.status_code == 401
    assert client.put(f"/api/food/meals/{KEY}", json=meal()).status_code == 401


def test_the_same_write_twice_is_one_row(food) -> None:
    first = food.log_meal(KEY, name=" Ramen ")
    assert first == food.log_meal(KEY, name=" Ramen ")
    assert (first["name"], first["kcal"], first["day"]) == ("Ramen", 500, "2026-12-20")
    assert food.log()["meals"] == [first]


def test_an_older_or_equal_write_loses_and_a_newer_one_replaces_the_row(food) -> None:
    food.log_meal(KEY, 5, kcal=700)
    assert food.log_meal(KEY, 1, kcal=300)["kcal"] == 700
    assert food.log_meal(KEY, 5, kcal=300)["kcal"] == 700
    newer = food.put(
        f"meals/{KEY}", meal(9, day="2026-12-19") | {"created_at": "2026-02-02T00:00Z"}
    )
    assert (newer["kcal"], newer["day"]) == (500, "2026-12-19")
    # What the agent pages by stays where it was.
    assert newer["created_at"].startswith("2026-01-01T12:00")


def test_a_deleted_row_leaves_the_log_but_can_be_read(food) -> None:
    deleted_at = T0.isoformat()
    food.log_meal(KEY)
    food.log_meal(KEY, 2, deleted_at=deleted_at)
    favourite = body(0, name="Ramen", kcal=650)
    food.put(f"favourites/{KEY}", favourite)
    food.put(f"favourites/{KEY}", favourite | body(2) | {"deleted_at": deleted_at})
    log = food.log()
    assert (log["meals"], log["favourites"]) == ([], [])
    for kind in ("meals", "favourites"):
        row = food.client.get(f"/api/food/{kind}/{KEY}")
        assert row.status_code == 200 and row.json()["deleted_at"]
        assert food.client.get(f"/api/food/{kind}/{uuid.uuid4()}").status_code == 404
    assert food.log_meal(KEY, 1)["deleted_at"]  # an older copy does not bring it back


def test_the_log_holds_the_asked_days_and_everything_the_form_needs(food) -> None:
    for day in ("2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21"):
        food.log_meal(day=day)
    for name in ("udon", "Curry"):
        food.put(f"favourites/{uuid.uuid4()}", body(name=name, kcal=600))
    goal = food.set_goal("2026-01-01", 2000)
    log = food.log("2026-12-19", "2026-12-20")
    assert [m["day"] for m in log["meals"]] == ["2026-12-19", "2026-12-20"]
    assert [f["name"] for f in log["favourites"]] == ["Curry", "udon"]
    assert (log["goals"], log["settings"]) == ([goal], None)
    settings = food.settings("21:30", 60)
    assert food.log("2026-12-19", "2026-12-20")["settings"] == settings


def test_settings_are_one_row_and_the_newest_wins(food) -> None:
    food.settings("20:00", 540, minutes=5)
    assert food.settings("22:00", 60, minutes=1)["dinner_from"] == "20:00"
    assert food.settings(None, 60, minutes=6)["dinner_from"] is None
    assert food.log()["settings"]["utc_offset_minutes"] == 60


@pytest.mark.parametrize(
    ("path", "json"),
    [
        (f"meals/{KEY}", meal(kcal=-1)),
        (f"meals/{KEY}", meal(kcal=20_001)),
        (f"meals/{KEY}", meal(kcal=1.5)),
        (f"meals/{KEY}", meal(slot="brunch")),
        (f"meals/{KEY}", meal(day="0206-12-20")),
        (f"meals/{KEY}", meal(day="2026-02-30")),
        (f"meals/{KEY}", meal(name="x" * 201)),
        (f"favourites/{KEY}", body(name="  ", kcal=1)),
        (f"goals/{KEY}", body(from_day="2026-12-20", kcal=0)),
        (f"goals/{KEY}", body(from_day="2026-12-20")),  # "no goal" must be said
        ("settings", {"dinner_from": "15:59", "utc_offset_minutes": 0, "updated_at": T0}),
        ("settings", {"dinner_from": "24:00", "utc_offset_minutes": 0, "updated_at": T0}),
        ("settings", {"dinner_from": "٢٠:00", "utc_offset_minutes": 0, "updated_at": T0}),
        ("settings", {"dinner_from": None, "utc_offset_minutes": 900, "updated_at": T0}),
    ],
)
def test_what_the_tables_should_not_hold_is_refused(food, path, json) -> None:
    if "updated_at" in json:
        json = json | {"updated_at": T0.isoformat()}
    food.put(path, json, status=422)


def test_a_queued_write_is_applied_once_and_refused_with_a_reason(food) -> None:
    def sync(kind: str, body: dict) -> dict:
        operation = {"plugin": "food", "kind": kind, "id": KEY, "body": body}
        response = food.client.post("/api/sync", json={"operations": [operation]})
        return response.json()["results"][0]

    for _ in range(2):
        assert sync("meals", meal(5))["status"] == "applied"
        assert sync("favourites", body(5, name="Ramen", kcal=650))["status"] == "applied"
    assert sync("meals", meal(1))["status"] == "kept"
    assert sync("favourites", body(1, name="Old", kcal=1))["status"] == "kept"
    refused = sync("meals", meal(9, kcal=99_999))
    assert refused["status"] == "refused" and refused["detail"].startswith("kcal: ")
    log = food.log()
    assert (len(log["meals"]), len(log["favourites"])) == (1, 1)


# ---- two writers ----

WRITES = {
    "food_meals": lambda minutes, s: put_meal(
        uuid.UUID(KEY), FoodMealIn(**meal(minutes, kcal=minutes)), s
    ),
    "food_favourites": lambda minutes, s: put_favourite(
        uuid.UUID(KEY), FoodFavouriteIn(**body(minutes, name="x", kcal=minutes)), s
    ),
    "food_goals": lambda minutes, s: put_goal(
        uuid.UUID(KEY), FoodGoalIn(**body(minutes, from_day="2026-12-20", kcal=minutes)), s
    ),
    "food_settings": lambda minutes, s: put_settings(
        FoodSettingsIn(utc_offset_minutes=minutes, updated_at=body(minutes)["updated_at"]), s
    ),
}


@pytest.mark.parametrize("table", WRITES)
@pytest.mark.parametrize("exists", [True, False], ids=["update", "first-put"])
@pytest.mark.parametrize(("mine", "theirs"), [(5, 10), (10, 5)], ids=["older", "newer"])
def test_of_two_writers_at_once_the_newer_one_wins(
    food_session, table, exists, mine, theirs
) -> None:
    put = WRITES[table]
    if exists:
        put(1, food_session)
    with rival_after_read(table, lambda s: put(theirs, s)):
        put(mine, food_session)
    column = "utc_offset_minutes" if table == "food_settings" else "kcal"
    with Session(get_engine()) as session:
        stored = session.connection().exec_driver_sql(f"SELECT {column} FROM {table}").all()
    assert stored == [(10,)]
