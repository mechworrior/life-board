"""Figures and goods on the screens (docs/plugins/ani-colle.md, step 3): the kind filter of the
list and the JAN questions of check-owned. The rules themselves are in fixtures/check_owned.json."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from lifeboard.main import create_app
from tests.clients import auth_client

T0 = "2026-01-01T12:00:00Z"
JAN = "4900000000023"


@pytest.fixture
def client(library_session: Session) -> TestClient:
    return auth_client(create_app())


def _put(client: TestClient, **fields: Any) -> str:
    item_id = str(uuid.uuid4())
    body = {"status": "owned", "created_at": T0, "updated_at": T0} | fields
    assert client.put(f"/api/library/items/{item_id}", json=body).status_code == 200
    return item_id


def _titles(client: TestClient, **params: str) -> list[str]:
    items = client.get("/api/library/items", params=params).json()["items"]
    return [i["title"] for i in items]


def _seed(client: TestClient) -> dict[str, str]:
    return {
        "book": _put(client, title="本", isbn13="9784065411100"),
        "old": _put(client, title="雑誌", kind="book"),
        "figure": _put(client, kind="figure", title="像", jan=JAN, franchise="F"),
        "goods": _put(client, kind="goods", title="缶バッジ", attrs={"type": "can badge"}),
    }


def test_the_list_filters_by_kind(client) -> None:
    _seed(client)
    assert sorted(_titles(client)) == sorted(["本", "雑誌", "像", "缶バッジ"])
    assert sorted(_titles(client, kind="book")) == sorted(["本", "雑誌"])
    assert _titles(client, kind="figure") == ["像"]
    assert _titles(client, kind="goods") == ["缶バッジ"]
    assert client.get("/api/library/items", params={"kind": "magazine"}).status_code == 422


def test_the_kind_filter_goes_with_search_and_status(client) -> None:
    _seed(client)
    _put(client, kind="figure", title="像2", status="wishlist", franchise="F")
    assert _titles(client, kind="figure", q="F", status="wishlist") == ["像2"]
    assert _titles(client, kind="book", q="F") == []


def test_check_owned_by_jan_and_kind(client) -> None:
    ids = _seed(client)
    for params in ({"jan": JAN}, {"jan": JAN, "kind": "figure"}, {"jan": JAN, "kind": "goods"}):
        r = client.get("/api/library/check-owned", params=params)
        assert r.status_code == 200, r.text
        assert r.json()["verdict"] == "owned"
        assert [i["id"] for i in r.json()["items"]] == [ids["figure"]]
        assert r.json()["lookup_unavailable"] is False
    # A book question never sees it.
    book = client.get("/api/library/check-owned", params={"jan": JAN, "kind": "book"}).json()
    assert book["verdict"] == "not_found"
    plain = client.get("/api/library/check-owned", params={"title": "像"}).json()
    assert plain["verdict"] == "not_found"


def test_check_owned_by_title_with_what_the_question_knows(client) -> None:
    _put(client, kind="figure", title="フリーレン", attrs={"maker": "GSC", "characters": ["A"]})
    ask = client.get("/api/library/check-owned", params={"kind": "figure", "title": "フリーレン"})
    assert ask.json()["verdict"] == "owned"
    other = client.get(
        "/api/library/check-owned",
        params={"kind": "figure", "title": "フリーレン", "characters": ["A", "B"]},
    )
    assert other.json()["verdict"] == "maybe"
    maker = client.get(
        "/api/library/check-owned",
        params={"kind": "figure", "title": "フリーレン", "maker": "Other"},
    )
    assert maker.json()["verdict"] == "not_found"


def test_check_owned_never_asks_ndl_for_a_jan(client) -> None:
    # A figure question with an ISBN-looking number: no lookup, so no network is needed.
    r = client.get(
        "/api/library/check-owned", params={"kind": "figure", "isbn": "9784065411100", "title": "x"}
    )
    assert r.status_code == 200 and r.json()["lookup_unavailable"] is False


@pytest.mark.parametrize("jan", ["4900000000024", "123", "abc", "490000000002"])
def test_a_bad_jan_is_422(client, jan) -> None:
    assert client.get("/api/library/check-owned", params={"jan": jan}).status_code == 422


def test_a_question_needs_something_to_ask(client) -> None:
    assert client.get("/api/library/check-owned", params={"kind": "figure"}).status_code == 422
    assert client.get("/api/library/check-owned", params={"jan": " "}).status_code == 422
