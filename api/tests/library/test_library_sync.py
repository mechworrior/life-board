"""Library writes through POST /api/sync, and the /changes feed behind the offline copy."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.main import create_app
from lifeboard.plugins.library import db
from lifeboard.plugins.library.models import LibraryItem, LibraryItemIn
from lifeboard.plugins.library.ndl import retry_pending
from lifeboard.plugins.library.routes import put_item
from tests.clients import auth_client
from tests.library.conftest import rival_after_read

SHANGRILA = "9784065411100"
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
KEY = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def client(library_session: Session) -> TestClient:
    return auth_client(create_app())


def _body(minutes: int = 0, **kw: Any) -> dict[str, Any]:
    at = (T0 + timedelta(minutes=minutes)).isoformat()
    return {"status": "owned", "title": "Mine", "created_at": T0.isoformat(), "updated_at": at} | kw


def _op(body: dict[str, Any], id: str = KEY, kind: str = "items") -> dict[str, Any]:
    return {"plugin": "library", "kind": kind, "id": id, "body": body}


def _sync(client: TestClient, *operations: dict[str, Any]) -> list[tuple[str, str | None]]:
    response = client.post("/api/sync", json={"operations": list(operations)})
    assert response.status_code == 200, response.text
    return [(r["status"], r["detail"]) for r in response.json()["results"]]


def _items(client: TestClient) -> list[dict[str, Any]]:
    return client.get("/api/library/items", params={"include_deleted": True}).json()["items"]


# ---- sync ----


def test_the_same_batch_twice_is_one_row(client: TestClient) -> None:
    for _ in range(2):
        assert _sync(client, _op(_body())) == [("applied", None)]
    assert [(i["id"], i["title"]) for i in _items(client)] == [(KEY, "Mine")]


def test_an_older_write_is_kept_out(client: TestClient) -> None:
    assert client.put(f"/api/library/items/{KEY}", json=_body(5, title="Newer")).status_code == 200
    assert _sync(client, _op(_body(1, title="Older"))) == [("kept", None)]
    assert _items(client)[0]["title"] == "Newer"


def test_create_then_edit_in_one_batch(client: TestClient) -> None:
    edit = _body(1, title="Edited")
    assert _sync(client, _op(_body()), _op(edit)) == [("applied", None)] * 2
    # The other way round the later edit wins too.
    other = str(uuid.uuid4())
    assert _sync(client, _op(edit, other), _op(_body(), other)) == [
        ("applied", None),
        ("kept", None),
    ]
    assert {i["title"] for i in _items(client)} == {"Edited"}


def test_what_the_put_route_refuses_is_refused_with_its_reason(client: TestClient) -> None:
    other = str(uuid.uuid4())
    results = _sync(
        client,
        _op(_body(isbn13="123"), str(uuid.uuid4())),
        _op(_body(status="stolen"), str(uuid.uuid4())),
        _op(_body(updated_at="2026-01-01T00:00:00"), str(uuid.uuid4())),
        _op(_body(title="Fine"), other),
    )
    assert results[0] == ("refused", "invalid ISBN")
    assert results[1][0] == "refused" and results[1][1].startswith("status: ")
    assert results[2][0] == "refused" and results[2][1].startswith("updated_at: ")
    assert results[3] == ("applied", None)
    assert [i["id"] for i in _items(client)] == [other]


def test_a_collection_syncs_too(client: TestClient) -> None:
    body = {"name": "Manga", "created_at": T0.isoformat(), "updated_at": T0.isoformat()}
    for _ in range(2):
        assert _sync(client, _op(body, kind="collections")) == [("applied", None)]
    listed = client.get("/api/library/collections").json()["collections"]
    assert [c["name"] for c in listed] == ["Manga"]
    older = body | {"name": "Older", "updated_at": (T0 - timedelta(minutes=1)).isoformat()}
    assert _sync(client, _op(older, kind="collections")) == [("kept", None)]


@pytest.mark.parametrize(("queued", "direct"), [(5, 10), (10, 5)], ids=["older", "newer"])
def test_a_direct_put_during_the_sync_newest_wins(client: TestClient, queued, direct) -> None:
    body = LibraryItemIn.model_validate(_body(direct, title="Direct"))
    with rival_after_read("library_items", lambda s: put_item(uuid.UUID(KEY), body, s)):
        _sync(client, _op(_body(queued, title="Queued")))
    assert [i["title"] for i in _items(client)] == ["Queued" if queued > direct else "Direct"]


# ---- changes ----


def _changes(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/api/library/changes", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _pull(client: TestClient, limit: int, after: dict[str, Any] | None = None) -> list[dict]:
    """Every page after a position, as the phone pulls them."""
    out: list[dict] = []
    position = dict(after or {})
    while True:
        page = _changes(client, limit=limit, **position)
        out += page["items"]
        if page["items"]:
            last = page["items"][-1]
            position = {"after": last["received_at"], "after_id": last["id"]}
        if not page["more"]:
            return out


def _after(item: dict[str, Any]) -> dict[str, Any]:
    return {"after": item["received_at"], "after_id": item["id"]}


def test_a_microsecond_newer_wins(client: TestClient) -> None:
    # What an edit of a waiting row relies on (docs/adr/0017).
    id = str(uuid.uuid4())
    first = _body() | {"updated_at": "2026-01-01T00:00:00.000Z", "title": "First"}
    second = first | {"updated_at": "2026-01-01T00:00:00.000001Z", "title": "Second"}
    assert _sync(client, _op(first, id)) == [("applied", None)]
    assert _sync(client, _op(second, id)) == [("applied", None)]
    assert _sync(client, _op(first, id)) == [("kept", None)]
    assert client.get(f"/api/library/items/{id}").json()["title"] == "Second"


@pytest.mark.parametrize("limit", [1, 2, 3, 100])
def test_changes_pages_through_everything_once(client: TestClient, limit: int) -> None:
    ids = [str(uuid.uuid4()) for _ in range(5)]
    _sync(client, *[_op(_body(), id) for id in ids])
    assert [i["id"] for i in _pull(client, limit)] == ids


@pytest.mark.parametrize("limit", [1, 2, 3, 100])
def test_changes_pages_through_rows_with_one_received_at(client: TestClient, limit: int) -> None:
    # Rows from before received_at was strictly increasing can share one.
    ids = sorted(str(uuid.uuid4()) for _ in range(5))
    _sync(client, *[_op(_body(), id) for id in ids])
    with get_engine().begin() as connection:
        connection.execute(update(LibraryItem).values(received_at=T0))
    assert [i["id"] for i in _pull(client, limit)] == ids


def test_changes_after_a_position_are_the_later_writes_and_tombstones(client: TestClient) -> None:
    ids = [str(uuid.uuid4()) for _ in range(3)]
    _sync(client, *[_op(_body(), id) for id in ids])
    seen = _pull(client, 100)
    assert _pull(client, 100, _after(seen[-1])) == []
    deleted = _body(1, deleted_at=T0.isoformat())
    # Written late with an old updated_at: received_at decides, not the device's clock.
    late = str(uuid.uuid4())
    _sync(client, _op(deleted, ids[0]), _op(_body(-600), late))
    later = _pull(client, 100, _after(seen[-1]))
    assert [(i["id"], i["deleted_at"] is not None) for i in later] == [
        (ids[0], True),
        (late, False),
    ]


def test_a_row_is_never_missed_when_the_clock_stands_still_or_steps_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows ticks every 16 ms, and NTP can step a clock back: the order must hold regardless.
    times = iter([T0, T0, T0 - timedelta(hours=1), T0 - timedelta(hours=1)])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(times)

    monkeypatch.setattr(db, "datetime", Clock)
    position: dict[str, Any] = {}
    for id in ("f" * 8, "e" * 8, "d" * 8, "c" * 8):
        key = f"{id}-2222-4333-8444-555555555555"
        _sync(client, _op(_body(), key))
        new = _pull(client, 100, position)
        assert [i["id"] for i in new] == [key]
        position = _after(new[-1])


def test_details_found_later_are_a_change(client: TestClient, make_ndl_client) -> None:
    _sync(client, _op(_body(title=None, isbn13=SHANGRILA)))
    before = _pull(client, 100)
    assert before[0]["metadata"] is None
    with Session(get_engine()) as session:
        assert asyncio.run(retry_pending(session, make_ndl_client())) == 1
    after = _pull(client, 100, _after(before[-1]))
    assert [i["id"] for i in after] == [KEY]
    assert after[0]["metadata"]["title"]
    assert after[0]["updated_at"] == before[0]["updated_at"]


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 1001}, {"after": "x"}, {"after": "2026-01-01T00:00:00"}],
)
def test_changes_refuses_bad_parameters(client: TestClient, params: dict) -> None:
    assert client.get("/api/library/changes", params=params).status_code == 422
