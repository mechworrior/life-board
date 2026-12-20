import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from lifeboard.core.db import get_session
from lifeboard.plugins.library import routes
from lifeboard.plugins.library.models import LibraryItem
from lifeboard.plugins.library.ndl import NdlClient, get_ndl_client
from lifeboard.plugins.library.routes import router

SHANGRILA = "9784065411100"
NONE = "9784999999903"
OTHER = "9784065390924"
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _ts(minutes: int = 0) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


def _body(minutes: int = 0, **kw) -> dict:
    body = {"status": "owned", "title": "Mine", "created_at": _ts(), "updated_at": _ts(minutes)}
    body.update(kw)
    return body


@pytest.fixture
def client_with(library_session: Session):
    """Build a context-managed client whose routes use the given NDL client."""

    def make(ndl: NdlClient) -> TestClient:
        app = FastAPI()
        app.include_router(router, prefix="/api/library")

        def session_dep():
            yield library_session

        async def ndl_dep():
            return ndl

        app.dependency_overrides[get_session] = session_dep
        app.dependency_overrides[get_ndl_client] = ndl_dep
        return TestClient(app)

    return make


@pytest.fixture
def client(client_with, make_ndl_client):
    with client_with(make_ndl_client()) as c:
        yield c


def _add(client: TestClient, minutes: int = 0, **kw) -> str:
    item_id = str(uuid.uuid4())
    r = client.put(f"/api/library/items/{item_id}", json=_body(minutes, **kw))
    assert r.status_code == 200, r.text
    return item_id


def _list(client: TestClient, **params) -> list[dict]:
    r = client.get("/api/library/items", params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _titles(client: TestClient, **params) -> list[str]:
    return [i["title"] for i in _list(client, **params)]


def test_items_empty(client) -> None:
    assert _list(client) == []


def test_items_search_japanese(client) -> None:
    _add(client, title="シャングリラ・フロンティア", series="シャングリラ・フロンティア")
    _add(client, title="別の本")
    assert _titles(client, q="フロンティア") == ["シャングリラ・フロンティア"]
    assert _titles(client, q="シャングリラフロンティア") == ["シャングリラ・フロンティア"]
    assert _titles(client, q="本") == ["別の本"]
    assert _titles(client, q="zzz") == []
    assert len(_list(client, q="  ")) == 2


def test_items_filter_status(client) -> None:
    _add(client, title="a", status="owned")
    _add(client, title="b", status="wishlist")
    assert _titles(client, status="wishlist") == ["b"]
    assert client.get("/api/library/items", params={"status": "bogus"}).status_code == 422


def test_items_filter_collection(client) -> None:
    cid = str(uuid.uuid4())
    _add(client, title="in", collection_ids=[cid])
    _add(client, title="out")
    assert _titles(client, collection_id=cid) == ["in"]
    assert _titles(client, collection_id=str(uuid.uuid4())) == []


def test_items_filter_series_ignores_dots_and_falls_back_to_metadata(
    client, library_session, ndl_xml
) -> None:
    _add(client, title="mine", series="シャングリラ・フロンティア", series_index="1")
    _add(client, title="other", series="別シリーズ")
    meta_id = _add(client, title="meta", isbn13=SHANGRILA)
    client.get("/api/library/lookup", params={"isbn": SHANGRILA})
    row = library_session.get(LibraryItem, meta_id)
    assert row is not None
    row.lookup_metadata = {"series": "シャングリラフロンティア", "series_index": "24"}
    library_session.add(row)
    library_session.commit()
    assert sorted(_titles(client, series="シャングリラフロンティア")) == ["meta", "mine"]
    assert sorted(_titles(client, series="シャングリラ・フロンティア")) == ["meta", "mine"]
    assert _titles(client, series="nope") == []


def test_items_filter_updated_since_uses_received_at(client, library_session) -> None:
    old = _add(client, title="old")
    new = _add(client, title="new")
    row = library_session.get(LibraryItem, old)
    assert row is not None
    row.received_at = T0
    library_session.add(row)
    library_session.commit()
    since = (T0 + timedelta(days=1)).isoformat()
    ids = [i["id"] for i in _list(client, updated_since=since)]
    assert ids == [new]
    assert len(_list(client, updated_since=T0.isoformat())) == 2
    assert (
        client.get("/api/library/items", params={"updated_since": "2026-01-01"}).status_code == 422
    )


def test_items_include_deleted(client) -> None:
    gone = _add(client, title="gone")
    _add(client, title="kept")
    client.put(f"/api/library/items/{gone}", json=_body(5, title="gone", deleted_at=_ts(5)))
    assert _titles(client) == ["kept"]
    assert sorted(_titles(client, include_deleted="true")) == ["gone", "kept"]


def test_items_order_by_series_volume_then_title(client) -> None:
    _add(client, title="B 10", series="B", series_index="10")
    _add(client, title="B 2", series="B", series_index="第2巻")
    _add(client, title="B extra", series="B")
    _add(client, title="A 1", series="A", series_index="1")
    _add(client, title="Aa standalone")
    _add(client, title="C standalone")
    assert _titles(client) == [
        "A 1",
        "Aa standalone",
        "B 2",
        "B 10",
        "B extra",
        "C standalone",
    ]


def test_item_detail_and_404(client) -> None:
    item_id = _add(client, title="x")
    assert client.get(f"/api/library/items/{item_id}").json()["title"] == "x"
    client.put(f"/api/library/items/{item_id}", json=_body(5, title="x", deleted_at=_ts(5)))
    assert client.get(f"/api/library/items/{item_id}").json()["deleted_at"] is not None
    assert client.get(f"/api/library/items/{uuid.uuid4()}").status_code == 404
    assert client.get("/api/library/items/not-a-uuid").status_code == 422


def _coll(minutes: int = 0, **kw) -> dict:
    body = {
        "name": "Manga",
        "description": None,
        "sort_order": 0,
        "created_at": _ts(),
        "updated_at": _ts(minutes),
        "deleted_at": None,
    }
    body.update(kw)
    return body


def test_collections_lww(client) -> None:
    cid = str(uuid.uuid4())
    url = f"/api/library/collections/{cid}"
    first = client.put(url, json=_coll(name="One")).json()
    assert first["name"] == "One"
    assert first["received_at"]
    assert client.put(url, json=_coll(-5, name="Older")).json()["name"] == "One"
    assert client.put(url, json=_coll(0, name="Equal")).json()["name"] == "One"
    assert client.put(url, json=_coll(5, name="Newer", sort_order=3)).json()["sort_order"] == 3
    listed = client.get("/api/library/collections").json()["collections"]
    assert [c["name"] for c in listed] == ["Newer"]


def test_collections_order_and_deleted(client) -> None:
    for name, order in (("b", 1), ("a", 1), ("z", 0)):
        client.put(
            f"/api/library/collections/{uuid.uuid4()}", json=_coll(name=name, sort_order=order)
        )
    client.put(
        f"/api/library/collections/{uuid.uuid4()}", json=_coll(name="dead", deleted_at=_ts(1))
    )
    listed = client.get("/api/library/collections").json()["collections"]
    assert [c["name"] for c in listed] == ["z", "a", "b"]


def test_collections_naive_datetime_is_422(client) -> None:
    r = client.put(
        f"/api/library/collections/{uuid.uuid4()}", json=_coll(created_at="2026-01-01T00:00:00")
    )
    assert r.status_code == 422


def _check(client: TestClient, **params):
    return client.get("/api/library/check-owned", params=params)


def test_check_owned_by_isbn(client) -> None:
    item_id = _add(client, isbn13=SHANGRILA)
    body = _check(client, isbn=SHANGRILA).json()
    assert body["verdict"] == "owned"
    assert [i["id"] for i in body["items"]] == [item_id]


def test_check_owned_different_edition(client) -> None:
    _add(client, title="mine", series="シャングリラフロンティア", series_index="24", isbn13=OTHER)
    client.get("/api/library/lookup", params={"isbn": SHANGRILA})
    body = _check(client, isbn=SHANGRILA).json()
    assert body["verdict"] == "different_edition"
    assert [i["title"] for i in body["items"]] == ["mine"]


def test_check_owned_by_title_and_not_found(client) -> None:
    _add(client, title="吾輩は猫である", status="wishlist")
    assert _check(client, title="吾輩は猫である").json()["verdict"] == "wishlist"
    body = _check(client, title="吾輩").json()
    assert (body["verdict"], [i["title"] for i in body["items"]]) == ("maybe", ["吾輩は猫である"])
    body = _check(client, isbn=NONE).json()
    assert body == {"verdict": "not_found", "items": [], "lookup_unavailable": False}


def test_check_owned_422(client) -> None:
    assert _check(client).status_code == 422
    assert _check(client, isbn="", title=" ").status_code == 422
    assert _check(client, isbn="123", title="x").status_code == 422


def test_series_status_gaps(client) -> None:
    for vol in ("1", "2", "5"):
        _add(client, series="シャングリラ・フロンティア", series_index=vol)
    _add(client, series="シャングリラ・フロンティア", series_index="特装版")
    _add(client, series="シャングリラ・フロンティア", series_index="9", status="wishlist")
    body = client.get(
        "/api/library/series-status", params={"series": "シャングリラフロンティア"}
    ).json()
    assert body["owned_volumes"] == [1, 2, 5]
    assert body["gaps"] == [3, 4]
    assert body["highest"] == 5
    assert body["other_volumes"] == ["特装版"]
    assert client.get("/api/library/series-status").status_code == 422
    empty = client.get("/api/library/series-status", params={"series": "none"}).json()
    assert empty["owned_volumes"] == [] and empty["highest"] is None


def test_check_owned_empty_after_normalizing_is_422(client) -> None:
    _add(client, title="Dune")
    assert _check(client, title="・").status_code == 422
    assert _check(client, creator="・", title=" ").status_code == 422


OWNED_24 = {"title": "mine", "series": "シャングリラフロンティア", "series_index": "24"}


def test_check_owned_looks_up_an_isbn_never_seen_before(client, ndl_calls) -> None:
    _add(client, **OWNED_24, isbn13=OTHER)
    body = _check(client, isbn=SHANGRILA).json()
    assert body["verdict"] == "different_edition"
    assert [i["title"] for i in body["items"]] == ["mine"]
    assert _check(client, isbn=SHANGRILA).json() == body
    assert ndl_calls == [SHANGRILA]  # cached after the first time


def test_check_owned_exact_isbn_needs_no_lookup(client, ndl_calls) -> None:
    _add(client, isbn13=SHANGRILA)
    assert _check(client, isbn=SHANGRILA).json()["verdict"] == "owned"
    assert _check(client, title="Mine").json()["verdict"] == "owned"
    assert ndl_calls == []


def test_check_owned_deleted_copy_still_needs_the_lookup(client, ndl_calls) -> None:
    item_id = _add(client, isbn13=SHANGRILA)
    deleted = _body(5, isbn13=SHANGRILA, deleted_at=_ts(5))
    client.put(f"/api/library/items/{item_id}", json=deleted)
    _add(client, **OWNED_24, isbn13=OTHER)
    assert _check(client, isbn=SHANGRILA).json()["verdict"] == "different_edition"
    assert ndl_calls == [SHANGRILA]


def _raise(exc: Exception):
    raise exc


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: _raise(httpx.ConnectError("down", request=request)),
        lambda request: _raise(RuntimeError("bug")),
        lambda request: httpx.Response(503),
        lambda request: httpx.Response(200, text="<not xml"),
    ],
    ids=["unreachable", "unexpected", "503", "bad-xml"],
)
def test_check_owned_survives_a_failed_lookup(client_with, make_ndl_client, handler) -> None:
    with client_with(make_ndl_client(handler)) as client:
        _add(client, **OWNED_24, isbn13=OTHER)
        r = _check(client, isbn=SHANGRILA)
        assert (r.status_code, r.json()) == (
            200,
            {"verdict": "not_found", "items": [], "lookup_unavailable": True},
        )
        assert _check(client, isbn=SHANGRILA, title="mine").json()["verdict"] == "owned"


def test_check_owned_does_not_wait_for_a_slow_lookup(client_with, monkeypatch) -> None:
    class Hanging(NdlClient):
        async def fetch_isbn(self, isbn13: str) -> str:
            await asyncio.sleep(30)
            raise AssertionError("not cancelled")

    monkeypatch.setattr(routes, "CHECK_OWNED_LOOKUP_S", 0.05)
    started = time.monotonic()
    with client_with(Hanging(httpx.AsyncClient())) as client:
        r = _check(client, isbn=SHANGRILA)
    assert (r.status_code, r.json()["verdict"]) == (200, "not_found")
    assert r.json()["lookup_unavailable"] is True
    assert time.monotonic() - started < 10


def test_check_owned_lookup_wait_is_bounded() -> None:
    assert 0 < routes.CHECK_OWNED_LOOKUP_S <= 5


@pytest.mark.parametrize("date", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"])
def test_dates_with_no_utc_form_are_422(client, date) -> None:
    for field in ("created_at", "updated_at", "deleted_at"):
        for kind, body in (("items", _body()), ("collections", _coll())):
            r = client.put(f"/api/library/{kind}/{uuid.uuid4()}", json=body | {field: date})
            assert r.status_code == 422, (kind, field)
    assert client.get("/api/library/items", params={"updated_since": date}).status_code == 422


def test_digits_that_are_not_ascii_are_not_an_isbn(client) -> None:
    for digit in ("\U00010a40", "١"):
        for isbn in (digit * 10, digit * 13):
            r = client.put(f"/api/library/items/{uuid.uuid4()}", json=_body(isbn13=isbn))
            assert r.status_code == 422
            assert client.get("/api/library/lookup", params={"isbn": isbn}).status_code == 422
            assert _check(client, isbn=isbn).status_code == 422


def test_sort_order_is_64_bit(client) -> None:
    def put(n: int):
        url = f"/api/library/collections/{uuid.uuid4()}"
        return client.put(url, json=_coll(sort_order=n)).status_code

    assert [put(2**63 - 1), put(-(2**63))] == [200, 200]
    assert [put(2**63), put(-(2**63) - 1)] == [422, 422]


def test_nul_in_a_query_is_422(client) -> None:
    for path, param in (
        ("items", "q"),
        ("items", "series"),
        ("items", "collection_id"),
        ("check-owned", "title"),
        ("check-owned", "creator"),
        ("series-status", "series"),
    ):
        r = client.get(f"/api/library/{path}", params={param: "ab\0cd"})
        assert r.status_code == 422, (path, param)


def test_check_owned_honours_creator(client) -> None:
    ours = _add(client, title="短編集", creators=[{"name": "山田, 浩子", "yomi": "ヤマダ ヒロコ"}])
    _add(client, title="短編集", creators=[{"name": "別の人"}])
    for creator in ("山田浩子", "やまだひろこ"):
        for params in ({"creator": creator}, {"creator": creator, "title": "短編集"}):
            body = _check(client, **params).json()
            assert (body["verdict"], [i["id"] for i in body["items"]]) == ("owned", [ours])
    assert _check(client, title="短編集", creator="知らない人").json()["verdict"] == "not_found"
