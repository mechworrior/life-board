import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from lifeboard.core.db import get_session
from lifeboard.plugins.library.fts import search_item_ids
from lifeboard.plugins.library.models import (
    LibraryItem,
    LibraryItemCollection,
    LibraryLookupCache,
)
from lifeboard.plugins.library.ndl import get_ndl_client, retry_pending
from lifeboard.plugins.library.routes import router

SHANGRILA = "9784065411100"
NONE = "9784999999903"
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _ts(minutes: int = 0) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


def _body(minutes: int = 0, **kw) -> dict:
    body = {"status": "owned", "title": "Mine", "created_at": _ts(), "updated_at": _ts(minutes)}
    body.update(kw)
    return body


@pytest.fixture
def client_factory(library_session: Session, make_ndl_client):
    clients: list[TestClient] = []

    def make(ndl_handler=None) -> TestClient:
        app = FastAPI()
        app.include_router(router, prefix="/api/library")
        ndl = make_ndl_client(ndl_handler)

        def session_dep() -> Iterator[Session]:
            yield library_session

        async def ndl_dep():
            return ndl

        app.dependency_overrides[get_session] = session_dep
        app.dependency_overrides[get_ndl_client] = ndl_dep
        client = TestClient(app)
        clients.append(client)
        return client

    yield make
    for c in clients:
        c.close()


@pytest.fixture
def client(client_factory) -> TestClient:
    return client_factory()


def _put(client: TestClient, item_id: str, body: dict) -> httpx.Response:
    return client.put(f"/api/library/items/{item_id}", json=body)


def test_create_item(client, library_session) -> None:
    item_id = str(uuid.uuid4())
    r = _put(
        client,
        item_id,
        _body(
            title="シャングリラ・フロンティア",
            series="シャングリラ・フロンティア",
            series_index="24",
            isbn13="978-4-06-541110-0",
            creators=[{"name": "硬梨菜", "yomi": "カタリナ", "role": "原作"}],
            attrs={"publisher": "講談社", "list_price": 1390},
            collection_ids=["c1", "c2", "c1"],
        ),
    )
    assert r.status_code == 200
    out = r.json()
    assert out["id"] == item_id
    assert out["isbn13"] == SHANGRILA
    assert out["metadata"] is None
    assert out["metadata_pending"] is True
    assert out["collection_ids"] == ["c1", "c2"]
    assert out["attrs"]["list_price"] == 1390
    assert out["received_at"] is not None
    assert out["lent_at"] is None
    joins = library_session.exec(select(LibraryItemCollection)).all()
    assert sorted(j.collection_id for j in joins) == ["c1", "c2"]
    assert search_item_ids(library_session, "フロンティア") == [item_id]


def test_uppercase_uuid_is_stored_canonical(client, library_session) -> None:
    item_id = uuid.uuid4()
    assert _put(client, str(item_id).upper(), _body()).status_code == 200
    assert library_session.get(LibraryItem, str(item_id)) is not None


def test_same_payload_twice_is_noop(client) -> None:
    item_id = str(uuid.uuid4())
    first = _put(client, item_id, _body()).json()
    second = _put(client, item_id, _body()).json()
    assert second == first
    assert second["received_at"] == first["received_at"]


def test_older_and_equal_updated_at_lose(client) -> None:
    item_id = str(uuid.uuid4())
    _put(client, item_id, _body(10, title="Current"))
    for minutes in (5, 10):
        r = _put(client, item_id, _body(minutes, title="Stale"))
        assert r.status_code == 200
        assert r.json()["title"] == "Current"


def test_newer_wins(client) -> None:
    item_id = str(uuid.uuid4())
    first = _put(client, item_id, _body(0, title="Old")).json()
    r = _put(client, item_id, _body(1, title="New")).json()
    assert r["title"] == "New"
    assert r["received_at"] >= first["received_at"]


def test_invalid_isbn_is_422(client) -> None:
    r = _put(client, str(uuid.uuid4()), _body(isbn13="978-4-06-541110-1"))
    assert r.status_code == 422


def test_naive_datetime_is_422(client) -> None:
    r = _put(client, str(uuid.uuid4()), _body(updated_at="2026-01-01T12:00:00"))
    assert r.status_code == 422


def test_bad_uuid_is_422(client) -> None:
    assert _put(client, "not-a-uuid", _body()).status_code == 422


def test_soft_delete_removes_fts_and_join_rows(client, library_session) -> None:
    item_id = str(uuid.uuid4())
    _put(client, item_id, _body(title="Deletable Book", collection_ids=["c1"]))
    assert search_item_ids(library_session, "deletable") == [item_id]
    r = _put(
        client, item_id, _body(1, title="Deletable Book", collection_ids=["c1"], deleted_at=_ts(1))
    )
    assert r.json()["deleted_at"] is not None
    assert search_item_ids(library_session, "deletable") == []
    assert library_session.exec(select(LibraryItemCollection)).all() == []


def test_lent_at_is_derived(client) -> None:
    item_id = str(uuid.uuid4())
    assert _put(client, item_id, _body(0)).json()["lent_at"] is None
    lent = _put(client, item_id, _body(5, status="lent", lent_to="Taro")).json()
    assert lent["lent_at"].startswith("2026-01-01T12:05")
    still = _put(client, item_id, _body(9, status="lent", lent_to="Taro", notes="x")).json()
    assert still["lent_at"] == lent["lent_at"]
    back = _put(client, item_id, _body(12, status="owned")).json()
    assert back["lent_at"] is None


def test_device_metadata_is_ignored(client) -> None:
    item_id = str(uuid.uuid4())
    r = _put(
        client,
        item_id,
        _body(metadata={"title": "forged"}, metadata_source="x", metadata_pending=False),
    ).json()
    assert r["metadata"] is None
    assert r["metadata_source"] is None
    assert r["metadata_pending"] is False  # no isbn, nothing to look up


def test_cache_hit_fills_metadata_on_create(client, library_session, ndl_xml) -> None:
    library_session.add(
        LibraryLookupCache(
            isbn13=SHANGRILA, source="ndl", status="found", raw=ndl_xml(SHANGRILA), fetched_at=T0
        )
    )
    library_session.commit()
    r = _put(client, str(uuid.uuid4()), _body(isbn13=SHANGRILA)).json()
    assert r["metadata_pending"] is False
    assert r["metadata_source"] == "ndl"
    assert r["metadata_fetched_at"].startswith("2026-01-01T12:00")
    assert r["metadata"]["series_index"] == "24"
    assert r["title"] == "Mine"


def test_changing_isbn_clears_old_metadata(client, library_session, ndl_xml) -> None:
    library_session.add(
        LibraryLookupCache(
            isbn13=SHANGRILA, source="ndl", status="found", raw=ndl_xml(SHANGRILA), fetched_at=T0
        )
    )
    library_session.commit()
    item_id = str(uuid.uuid4())
    assert _put(client, item_id, _body(isbn13=SHANGRILA)).json()["metadata"] is not None
    r = _put(client, item_id, _body(1, isbn13="9780000000002")).json()
    assert r["metadata"] is None
    assert r["metadata_pending"] is True
    r = _put(client, item_id, _body(2, isbn13=None)).json()
    assert r["metadata_pending"] is False


def test_newer_device_write_keeps_retried_metadata(
    client, library_session, make_ndl_client
) -> None:
    item_id = str(uuid.uuid4())
    assert _put(client, item_id, _body(isbn13=SHANGRILA)).json()["metadata_pending"] is True
    assert asyncio.run(retry_pending(library_session, make_ndl_client())) == 1
    # Drop the cache so only the stored item can still supply the metadata.
    library_session.delete(library_session.get(LibraryLookupCache, SHANGRILA))
    library_session.commit()

    # An offline device that never saw the metadata writes again with a newer timestamp.
    r = _put(client, item_id, _body(30, title="Edited", isbn13=SHANGRILA, notes="n")).json()
    assert r["title"] == "Edited"
    assert r["metadata"]["title"] == "シャングリラフロンティア"
    assert r["metadata_source"] == "ndl"
    assert r["metadata_pending"] is False


def test_put_never_calls_network(client_factory, ndl_calls) -> None:
    client = client_factory()
    _put(client, str(uuid.uuid4()), _body(isbn13=SHANGRILA))
    assert ndl_calls == []


def test_lookup_found_creates_no_item(client, library_session, ndl_calls) -> None:
    r = client.get("/api/library/lookup", params={"isbn": "978-4-06-541110-0"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "found"
    assert body["source"] == "ndl"
    assert body["fields"]["series_index"] == "24"
    assert body["metadata"]["ndl_bib_id"] == "034351108"
    assert ndl_calls == [SHANGRILA]
    assert library_session.exec(select(LibraryItem)).all() == []


def test_lookup_not_found(client, library_session) -> None:
    body = client.get("/api/library/lookup", params={"isbn": NONE}).json()
    assert body["status"] == "not_found"
    assert body["fields"] is None
    assert library_session.exec(select(LibraryItem).limit(1)).all() == []
    cached = library_session.get(LibraryLookupCache, NONE)
    assert cached is not None
    assert cached.status == "not_found"


def test_lookup_unavailable_on_connect_error(client_factory, library_session) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    r = client_factory(boom).get("/api/library/lookup", params={"isbn": SHANGRILA})
    assert r.status_code == 200
    assert r.json()["status"] == "unavailable"
    assert library_session.exec(select(LibraryItem)).all() == []
    assert library_session.exec(select(LibraryLookupCache)).all() == []


def test_lookup_invalid_isbn_is_422(client) -> None:
    assert client.get("/api/library/lookup", params={"isbn": "123"}).status_code == 422
    assert client.get("/api/library/lookup").status_code == 422


@pytest.mark.parametrize("winner_minutes", [0, 10])
def test_concurrent_first_put_redoes_upsert(
    client, library_session, monkeypatch, winner_minutes
) -> None:
    from lifeboard.core.db import get_engine
    from lifeboard.plugins.library import routes

    item_id = str(uuid.uuid4())
    real = routes._fill_lookup
    raced: list[bool] = []

    def racing(session, row) -> None:
        if not raced:
            raced.append(True)
            body = routes.LibraryItemIn.model_validate(
                _body(winner_minutes, title="Other") | {"creators": []}
            )
            with Session(get_engine()) as other:
                routes.put_item(uuid.UUID(item_id), body, other)
        real(session, row)

    monkeypatch.setattr(routes, "_fill_lookup", racing)
    r = _put(client, item_id, _body(5, title="Mine"))
    assert r.status_code == 200
    stored = library_session.get(LibraryItem, item_id, populate_existing=True)
    assert stored is not None
    # Last write wins: the 5-minute PUT beats a 0-minute row and loses to a 10-minute one.
    assert (stored.title, r.json()["title"]) == (
        ("Mine", "Mine") if winner_minutes == 0 else ("Other", "Other")
    )
