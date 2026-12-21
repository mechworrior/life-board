"""Figures and goods in the Library (docs/plugins/ani-colle.md, step 2): data, not screens."""

import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlmodel import Session

from lifeboard.core.settings import get_settings
from lifeboard.main import create_app
from lifeboard.plugins.library.fts import search_item_ids
from lifeboard.plugins.library.matching import (
    check_owned_for_session,
    check_owned_response,
    has_copy,
    series_status_for_session,
)
from lifeboard.plugins.library.models import FigureAttrs, GoodsAttrs, LibraryItemIn, LibraryItemOut
from lifeboard.plugins.library.normalize import normalize_text
from tests.clients import auth_client
from tests.library.conftest import API_DIR

T0 = "2026-01-01T12:00:00Z"
T1 = "2026-01-01T13:00:00Z"
T2 = "2026-01-01T14:00:00Z"
JAN13 = "4901234567894"
JAN8 = "12345670"
SERIES = "ONE PIECE"

FIGURE = {
    "kind": "figure",
    "status": "preordered",
    "title": "フリーレン 1/7スケール",
    "subtitle": "旅立ちの日",
    "title_yomi": "フリーレン",
    "series": None,
    "series_index": None,
    "edition": "限定版",
    "creators": [],
    "isbn13": None,
    "franchise": "葬送のフリーレン",
    "jan": JAN13,
    "quantity": 2,
    "price_paid": 28600,
    "shop": "あみあみ",
    "release": "2027-03",
    "attrs": {
        "maker": "グッドスマイルカンパニー",
        "characters": ["フリーレン", "フェルン"],
        "blind": False,
        "set_of": 2,
        "condition": "new",
        "event": "Comiket",
        "prize": "A賞",
        "list_price": 14300,
        "ordered_at": "2026-12-01",
        "deposit": 3000,
        "deposit_paid_at": "2026-12-02",
        "payment_due": "2027-02-20",
        "paid_at": "2027-02-18",
        "release_first": "2026-12",
        "remind_after": "2027-03-20",
        "line": "POP UP PARADE",
        "line_number": "42",
        "scale": "1/7",
        "sculptor": "原型師",
        "size_mm": 180,
    },
    "location": "棚A",
    "lent_to": None,
    "notes": "memo",
    "acquired_at": None,
    "collection_ids": ["c1"],
    "created_at": T0,
    "updated_at": T0,
    "deleted_at": None,
}
GOODS = FIGURE | {
    "kind": "goods",
    "status": "owned",
    "title": "アクリルスタンド",
    "jan": JAN8,
    "release": "2026-11-05",
    "attrs": {k: v for k, v in FIGURE["attrs"].items() if k in GoodsAttrs.model_fields}
    | {"type": "acrylic stand", "blind": True, "characters": ["フェルン"]},
}


@pytest.fixture
def client(library_session: Session) -> TestClient:
    return auth_client(create_app())


def _url(item_id: str) -> str:
    return f"/api/library/items/{item_id}"


def _sync(client: TestClient, item_id: str, body: dict[str, Any]) -> tuple[str, str | None]:
    op = {"plugin": "library", "kind": "items", "id": item_id, "body": body}
    r = client.post("/api/sync", json={"operations": [op]})
    assert r.status_code == 200, r.text
    result = r.json()["results"][0]
    return result["status"], result["detail"]


def _items(client: TestClient) -> list[dict[str, Any]]:
    return client.get("/api/library/items").json()["items"]


def test_the_bodies_use_every_field() -> None:
    assert FIGURE.keys() == LibraryItemIn.model_fields.keys()
    assert FIGURE["attrs"].keys() == FigureAttrs.model_fields.keys()
    assert set(GOODS["attrs"]) == set(GoodsAttrs.model_fields)


@pytest.mark.parametrize("body", [FIGURE, GOODS], ids=["figure", "goods"])
def test_a_figure_and_goods_round_trip_every_field_online(client, body) -> None:
    url = _url(str(uuid.uuid4()))
    put = client.put(url, json=body)
    assert put.status_code == 200, put.text
    got = client.get(url).json()
    assert got == put.json()
    assert {k: got[k] for k in body} == body


@pytest.mark.parametrize("body", [FIGURE, GOODS], ids=["figure", "goods"])
def test_a_figure_and_goods_round_trip_through_the_sync_path(client, body) -> None:
    item_id = str(uuid.uuid4())
    assert _sync(client, item_id, body) == ("applied", None)
    got = client.get(_url(item_id)).json()
    assert {k: got[k] for k in body} == body
    # What a device that reads /changes gets is the same row.
    changes = client.get("/api/library/changes").json()["items"]
    assert [c for c in changes if c["id"] == item_id] == [got]
    # And an edit of it, queued later, applies.
    edited = body | {"updated_at": T1, "quantity": 5, "franchise": "別の作品"}
    assert _sync(client, item_id, edited) == ("applied", None)
    got = client.get(_url(item_id)).json()
    assert (got["quantity"], got["franchise"]) == (5, "別の作品")


def test_the_attrs_of_a_kind_do_not_leak_into_another(client) -> None:
    book = {"status": "owned", "created_at": T0, "updated_at": T0, "attrs": {"maker": "x"}}
    assert client.put(_url(str(uuid.uuid4())), json=book).json()["attrs"].get("maker") is None
    stored = client.put(_url(str(uuid.uuid4())), json=FIGURE | {"attrs": {"type": "plush"}})
    assert "type" not in stored.json()["attrs"]


# ---- old clients must not wipe what they do not know ----


def _fresh(client: TestClient, body: dict[str, Any]) -> str:
    item_id = str(uuid.uuid4())
    assert client.put(_url(item_id), json=body).status_code == 200
    return item_id


def _old_body(updated_at: str = T2) -> dict[str, Any]:
    """What an app bundle from before the kinds sends: kind book, book attrs, no new column."""
    return {
        "kind": "book",
        "status": "owned",
        "title": "old app",
        "creators": [],
        "attrs": {},
        "collection_ids": [],
        "created_at": T0,
        "updated_at": updated_at,
    }


def test_an_old_body_cannot_turn_a_figure_into_a_book_or_wipe_it(client) -> None:
    item_id = _fresh(client, FIGURE)
    before = client.get(_url(item_id)).json()
    r = client.put(_url(item_id), json=_old_body())
    assert r.status_code == 422
    assert "kind" in r.text
    assert client.get(_url(item_id)).json() == before
    # Queued, it is refused with its reason and changes nothing.
    status, detail = _sync(client, item_id, _old_body())
    assert status == "refused" and "kind" in (detail or "")
    assert client.get(_url(item_id)).json() == before
    assert before["kind"] == "figure" and before["attrs"]["maker"] == FIGURE["attrs"]["maker"]


def test_an_old_body_for_a_stale_write_is_refused_too(client) -> None:
    item_id = _fresh(client, FIGURE | {"updated_at": T2})
    assert client.put(_url(item_id), json=_old_body(T1)).status_code == 422


def test_the_kind_is_fixed_after_creation_and_new_rows_take_a_known_one(client) -> None:
    item_id = _fresh(client, GOODS)
    for kind in ("book", "figure", "goods"):
        if kind != "goods":
            r = client.put(_url(item_id), json=GOODS | {"kind": kind, "updated_at": T2})
            assert r.status_code == 422, kind
    assert client.get(_url(item_id)).json()["kind"] == "goods"
    r = client.put(_url(str(uuid.uuid4())), json=_old_body() | {"kind": "magazine"})
    assert r.status_code == 422
    assert _sync(client, str(uuid.uuid4()), _old_body() | {"kind": "magazine"})[0] == "refused"


def test_a_row_of_an_older_kind_keeps_it(client, library_session) -> None:
    item_id = str(uuid.uuid4())
    _fresh(client, _old_body(T0) | {"title": "雑誌"})
    from lifeboard.plugins.library.models import LibraryItem

    row = library_session.get(
        LibraryItem, client.get("/api/library/items").json()["items"][0]["id"]
    )
    row.kind = "magazine"
    library_session.add(row)
    library_session.commit()
    body = _old_body(T2) | {"kind": "magazine", "title": "雑誌 2"}
    assert client.put(_url(row.id), json=body).status_code == 200
    assert client.get(_url(row.id)).json()["kind"] == "magazine"
    assert (
        client.put(
            _url(row.id), json=body | {"kind": "book", "updated_at": "2026-01-02T00:00:00Z"}
        ).status_code
        == 422
    )
    assert item_id  # unused id kept the test readable


def test_an_update_without_the_new_columns_keeps_them(client) -> None:
    book = {
        "kind": "book",
        "status": "owned",
        "title": "本",
        "created_at": T0,
        "updated_at": T0,
        "franchise": "作品",
        "jan": JAN13,
        "quantity": 3,
        "price_paid": 990,
        "shop": "店",
        "release": "2026-05",
    }
    item_id = _fresh(client, book)
    assert client.put(_url(item_id), json=_old_body() | {"title": "本 2"}).status_code == 200
    got = client.get(_url(item_id)).json()
    assert got["title"] == "本 2"
    assert {
        k: got[k] for k in ("franchise", "jan", "quantity", "price_paid", "shop", "release")
    } == {
        "franchise": "作品",
        "jan": JAN13,
        "quantity": 3,
        "price_paid": 990,
        "shop": "店",
        "release": "2026-05",
    }
    # A column sent as null is cleared: sent, not missing.
    client.put(
        _url(item_id), json=_old_body("2026-01-01T15:00:00Z") | {"franchise": None, "shop": None}
    )
    got = client.get(_url(item_id)).json()
    assert (got["franchise"], got["shop"], got["jan"]) == (None, None, JAN13)
    # The same through the queue.
    assert _sync(client, item_id, _old_body("2026-01-01T16:00:00Z")) == ("applied", None)
    assert client.get(_url(item_id)).json()["quantity"] == 3


# ---- validation ----


@pytest.mark.parametrize(
    "field, value",
    [
        ("jan", "490123456789"),  # 12 digits
        ("jan", "4901234567895"),  # check digit
        ("jan", "1234567"),
        ("jan", "12345679"),
        ("jan", "49012345678９4"),  # full-width digit
        ("jan", "abcdefgh"),
        ("jan", "4901234567894 1"),
        ("release", "2027 spring"),
        ("release", "TBD"),
        ("release", "2027-13"),
        ("release", "2027-00"),
        ("release", "2027-02-30"),
        ("release", "2027-3"),
        ("release", "2027/03"),
        ("release", "2027-03-15T00:00"),
        ("quantity", 2**63),
        ("quantity", None),
        ("price_paid", -(2**63) - 1),
        ("price_paid", 1.5),
        ("kind", "magazine"),
        ("attrs", {"condition": "mint"}),
        ("attrs", {"size_mm": 2**63}),
        ("attrs", {"characters": "フェルン"}),
        ("attrs", {"release_first": "soon"}),
        ("attrs", {"payment_due": "2027-02-30"}),
        ("attrs", "text"),
    ],
)
def test_bad_values_are_422_online_and_refused_when_queued(client, field, value) -> None:
    body = FIGURE | {field: value}
    r = client.put(_url(str(uuid.uuid4())), json=body)
    assert r.status_code == 422, (field, value, r.text)
    assert str(value) not in r.text or field == "kind" or len(str(value)) < 3
    assert _sync(client, str(uuid.uuid4()), body)[0] == "refused"
    assert _items(client) == []


DATE_ATTRS = ("ordered_at", "deposit_paid_at", "payment_due", "paid_at", "remind_after")


@pytest.mark.parametrize("year", ["0001-01-02", "1899-12-31", "3000-01-01", "9999-12-31"])
@pytest.mark.parametrize(
    "where, make",
    [
        *[(f"attrs.{n}", lambda v, n=n: {"attrs": {n: v}}) for n in DATE_ATTRS],
        ("release_first", lambda v: {"attrs": {"release_first": v}}),
        ("release", lambda v: {"release": v}),
        ("release-month", lambda v: {"release": v[:7]}),
        ("acquired_at", lambda v: {"acquired_at": v}),
    ],
)
def test_implausible_years_are_422_online_and_refused_when_queued(
    client, where, make, year
) -> None:
    body = FIGURE | make(year)
    assert client.put(_url(str(uuid.uuid4())), json=body).status_code == 422, (where, year)
    assert _sync(client, str(uuid.uuid4()), body)[0] == "refused"
    assert _items(client) == []


@pytest.mark.parametrize("year", ["1900-01-01", "2999-12-31"])
@pytest.mark.parametrize(
    "make",
    [
        *[(lambda v, n=n: {"attrs": {n: v}}) for n in DATE_ATTRS],
        lambda v: {"attrs": {"release_first": v}},
        lambda v: {"release": v},
        lambda v: {"release": v[:7]},
        lambda v: {"acquired_at": v},
    ],
)
def test_the_year_limits_themselves_are_stored(client, make, year) -> None:
    r = client.put(_url(str(uuid.uuid4())), json=FIGURE | make(year))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    "field, value",
    [
        ("jan", JAN8),
        ("jan", JAN13),
        ("jan", ""),
        ("jan", None),
        ("release", "2027-03"),
        ("release", "2028-02-29"),
        ("release", ""),
        ("release", None),
        ("quantity", 9999),
        ("price_paid", 1_000_000_000),
        ("price_paid", None),
    ],
)
def test_good_values_are_stored(client, field, value) -> None:
    item_id = str(uuid.uuid4())
    r = client.put(_url(item_id), json=FIGURE | {field: value})
    assert r.status_code == 200, r.text
    assert r.json()[field] == (value or None if isinstance(value, str) else value)


@pytest.mark.parametrize("kind", ["figure", "goods", "book"])
def test_hostile_attrs_never_give_a_5xx(client, kind) -> None:
    hostile = [
        [],
        "x" * 5000,
        {"characters": [None, 1, {"a": 1}]},
        {"characters": [["x"]]},
        {"deposit": 10**30},
        {"ordered_at": {"a": 1}},
        {"maker": ["x"]},
        {"blind": "maybe"},
        {"set_of": -(10**30)},
        {"a": {"b": {"c": [1, 2, {"d": None}]}}},
    ]
    for attrs in hostile:
        body = FIGURE | {"kind": kind, "attrs": attrs}
        r = client.put(_url(str(uuid.uuid4())), json=body)
        assert r.status_code in (200, 422), (attrs, r.status_code)
        assert _sync(client, str(uuid.uuid4()), body)[0] in ("applied", "refused")


# ---- books only ----


def _book_titled(client, **fields) -> str:
    body = {"status": "owned", "created_at": T0, "updated_at": T0} | fields
    return _fresh(client, body)


def test_a_figure_never_answers_a_book_question(client, library_session) -> None:
    book = _book_titled(client, title="ONE PIECE 3", series=SERIES, series_index="3")
    figure = _fresh(
        client,
        FIGURE
        | {
            "status": "owned",
            "title": "ONE PIECE 4",
            "series": SERIES,
            "series_index": "4",
            "isbn13": "9784088820002",
        },
    )
    goods = _fresh(client, GOODS | {"title": "ONE PIECE 5", "series": SERIES, "series_index": "5"})

    status = series_status_for_session(library_session, SERIES)
    assert (status.owned_volumes, status.gaps, status.highest) == ([3], [1, 2], 3)

    for asked in (
        {"title": "ONE PIECE 4"},
        {"title": "ONE PIECE 5"},
        {"isbn": "9784088820002"},
        {"series": SERIES, "volume": 4},
    ):
        result = check_owned_for_session(library_session, **asked)
        assert figure not in result.matches and goods not in result.matches, asked
        assert result.verdict in ("not_found", "maybe"), asked
    assert check_owned_for_session(library_session, title="ONE PIECE 3").matches == [book]
    # The route's answer, and has_copy, which decides whether NDL is asked.
    response = check_owned_response(library_session, title="ONE PIECE 4")
    assert [i.id for i in response.items] == [] or all(i.id == book for i in response.items)
    assert not has_copy(library_session, "9784088820002")
    # Nor does the agent's list see them.


def test_cancelled_is_not_a_copy_and_preordered_is_on_order(client, library_session) -> None:
    ordered = _book_titled(client, title="予約本", status="preordered", isbn13="9784065411100")
    cancelled = _book_titled(client, title="取消本", status="cancelled", isbn13="9784065390924")
    assert has_copy(library_session, "9784065411100")
    assert not has_copy(library_session, "9784065390924")
    result = check_owned_for_session(library_session, isbn="9784065411100")
    assert (result.verdict, result.matches) == ("preordered", [ordered])
    assert check_owned_for_session(library_session, isbn="9784065390924").matches == []
    assert cancelled


def test_the_status_filter_knows_the_new_statuses(client) -> None:
    ordered = _book_titled(client, title="予約本", status="preordered")
    _book_titled(client, title="取消本", status="cancelled")
    for status, titles in (("preordered", ["予約本"]), ("cancelled", ["取消本"])):
        r = client.get("/api/library/items", params={"status": status})
        assert [i["title"] for i in r.json()["items"]] == titles
    assert ordered


# ---- search, summary, entries ----


def test_franchise_and_characters_are_searchable(client) -> None:
    item_id = _fresh(client, FIGURE)
    book = _book_titled(client, title="別の本")
    for q in ("葬送のフリーレン", "フェルン", "フェ"):
        found = client.get("/api/library/items", params={"q": q}).json()["items"]
        assert [i["id"] for i in found] == [item_id], q
    assert book


def test_the_tile_counts_books_alone_under_the_old_keys(client, library_session) -> None:
    import asyncio

    from lifeboard.core.plugin import Ctx, DateRange
    from lifeboard.plugins.library.summary import summary

    _book_titled(client, title="本")
    _fresh(client, FIGURE | {"status": "owned"})
    _fresh(client, GOODS)  # quantity 2
    _fresh(client, FIGURE | {"title": "予約", "jan": None, "updated_at": T0})
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2026, 1, 2, tzinfo=UTC)
    ctx = Ctx(session=library_session, settings=get_settings())
    result = asyncio.run(summary(ctx, DateRange(start=start, end=end)))
    m = result.metrics
    assert (m["owned"], m["wishlist"], m["lent"], m["added"]) == (1, 0, 0, 1)
    assert len(m["recent"]) == 1
    assert m["by_kind"]["book"]["owned"] == 1
    assert m["by_kind"]["figure"] == {"owned": 2, "wishlist": 0, "lent": 0, "preordered": 2}
    assert m["by_kind"]["goods"]["owned"] == 2


def test_entries_list_every_kind_with_its_kind_franchise_and_jan(client, library_session) -> None:
    import asyncio

    from lifeboard.core.plugin import Ctx, EntriesQuery
    from lifeboard.plugins.library.entries import entries

    book = _book_titled(client, title="本")
    figure = _fresh(client, FIGURE)
    page = asyncio.run(
        entries(Ctx(session=library_session, settings=get_settings()), EntriesQuery(limit=10))
    )
    assert {e.id for e in page.entries} == {book, figure}
    by_id = {e.id: e.data for e in page.entries}
    assert by_id[book]["kind"] == "book"
    assert by_id[book]["jan"] is None
    assert by_id[figure]["kind"] == "figure"
    assert by_id[figure]["jan"] == FIGURE["jan"]
    assert by_id[figure]["franchise"] == FIGURE["franchise"]


def test_the_output_model_survives_stored_attrs_that_do_not_fit() -> None:
    row = {k: None for k in LibraryItemOut.model_fields} | {
        "id": "x",
        "kind": "figure",
        "status": "owned",
        "creators": [],
        "collection_ids": [],
        "quantity": 1,
        "metadata_pending": False,
        "attrs": {"condition": "mint", "size_mm": "big"},
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
        "received_at": datetime.now(UTC),
    }
    assert LibraryItemOut.model_validate(row).attrs == FigureAttrs()
    assert LibraryItemOut.model_validate(row | {"kind": "magazine", "attrs": {}}).attrs.model_dump()


# ---- the migration ----

OLD_HEAD = "f108bad36f32"


def _config() -> Config:
    return Config(toml_file=str(API_DIR / "pyproject.toml"))


def _db() -> sqlite3.Connection:
    return sqlite3.connect(get_settings().data_dir / "lifeboard.db")


def _insert_old_book(
    conn: sqlite3.Connection, item_id: str, title: str, fts: dict[str, str]
) -> None:
    now = "2026-01-01 00:00:00"
    conn.execute(
        "INSERT INTO library_items (id, kind, status, title, creators, attrs, collection_ids, "
        "metadata_pending, created_at, updated_at, received_at) "
        "VALUES (?, 'book', 'owned', ?, '[]', '{}', '[]', 0, ?, ?, ?)",
        (item_id, title, now, now, now),
    )
    cols = ["item_id", *fts]
    conn.execute(
        f"INSERT INTO library_items_fts ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
        (item_id, *fts.values()),
    )
    conn.commit()


def test_the_migration_keeps_search_working_both_ways(data_dir) -> None:
    command.upgrade(_config(), OLD_HEAD)
    with _db() as conn:
        _insert_old_book(
            conn,
            "a",
            "ＯＮＥ　ＰＩＥＣＥ",
            {
                "title": normalize_text("ＯＮＥ　ＰＩＥＣＥ"),
                "yomi": "わんぴーす",
                "series": "onepiece",
            },
        )
        # Text only a lookup fallback could have put there: a rebuild would lose it.
        _insert_old_book(
            conn,
            "b",
            "ワンピース",
            {
                "title": "ワンピース",
                "creators": "尾田栄一郎",
                "notes": normalize_text("from lookup only"),
            },
        )
        conn.execute("UPDATE library_items SET notes = NULL WHERE id = 'b'")
        conn.commit()
    command.upgrade(_config(), "head")

    from lifeboard.core.db import get_engine

    with Session(get_engine()) as session:
        assert search_item_ids(session, "ONE PIECE") == ["a"]
        assert search_item_ids(session, "ｏｎｅ") == ["a"]
        assert search_item_ids(session, "ワンピース") == ["b"]
        assert search_item_ids(session, "尾田") == ["b"]
        assert search_item_ids(session, "lookup only") == ["b"]
        assert search_item_ids(session, "わんぴ") == ["a"]
        # The new columns exist, empty, and the defaults hold.
        row = (
            session.connection()
            .exec_driver_sql(
                'SELECT franchise, jan, quantity, price_paid, shop, "release" FROM library_items '
                "WHERE id = 'a'"
            )
            .one()
        )
        assert tuple(row) == (None, None, 1, None, None, None)
        fts = (
            session.connection()
            .exec_driver_sql(
                "SELECT franchise, characters FROM library_items_fts WHERE item_id = 'a'"
            )
            .one()
        )
        assert tuple(fts) == ("", "") or tuple(fts) == (None, None)
        # An item saved now is indexed with the new columns.
        from lifeboard.plugins.library.fts import index_item
        from lifeboard.plugins.library.models import LibraryItem

        item = session.get(LibraryItem, "a")
        item.franchise = "ワンピース世界"
        item.attrs = {"characters": ["ルフィ"]}
        index_item(session, item)
        session.commit()
        assert search_item_ids(session, "ルフィ") == ["a"]
        assert search_item_ids(session, "世界") == ["a"]
    get_engine().dispose()

    command.downgrade(_config(), OLD_HEAD)
    with _db() as conn:
        columns = [r[1] for r in conn.execute("PRAGMA table_info(library_items)")]
        assert not {"franchise", "jan", "quantity", "price_paid", "shop", "release"} & set(columns)
        fts_columns = [r[1] for r in conn.execute("PRAGMA table_info(library_items_fts)")]
        assert fts_columns == ["item_id", "title", "yomi", "series", "creators", "notes"]
        hits = lambda q: [  # noqa: E731
            r[0]
            for r in conn.execute(
                "SELECT item_id FROM library_items_fts WHERE library_items_fts MATCH ?", (f'"{q}"',)
            )
        ]
        assert hits("onepiece") == ["a"]
        assert hits("fromlookuponly") == ["b"]
        assert hits("尾田栄一") == ["b"]
    command.upgrade(_config(), "head")


# ---- ranges ----


@pytest.mark.parametrize(
    "field, value",
    [
        ("quantity", 0),
        ("quantity", -1),
        ("quantity", 10000),
        ("quantity", 2**60),
        ("price_paid", -1),
        ("price_paid", 1_000_000_001),
        ("attrs", {"set_of": 0}),
        ("attrs", {"set_of": 10000}),
        ("attrs", {"list_price": -1}),
        ("attrs", {"list_price": 1_000_000_001}),
        ("attrs", {"deposit": -1}),
        ("attrs", {"deposit": 2**60}),
        ("attrs", {"size_mm": -5}),
        ("attrs", {"size_mm": 10**7}),
    ],
)
def test_out_of_range_numbers_are_422_and_refused_when_queued(client, field, value) -> None:
    body = FIGURE | {field: value}
    assert client.put(_url(str(uuid.uuid4())), json=body).status_code == 422
    assert _sync(client, str(uuid.uuid4()), body)[0] == "refused"


def test_the_edges_of_the_ranges_are_accepted(client) -> None:
    attrs = FIGURE["attrs"] | {"set_of": 1, "deposit": 0, "list_price": 0, "size_mm": 0}
    for body in (
        FIGURE | {"quantity": 1, "price_paid": 0, "attrs": attrs},
        FIGURE | {"quantity": 9999, "price_paid": 1_000_000_000},
    ):
        assert client.put(_url(str(uuid.uuid4())), json=body).status_code == 200


def test_a_huge_quantity_cannot_reach_the_tile(client, library_session) -> None:
    # by_kind sums quantity (at most 9999 a row), and the browser reads JSON numbers exactly up
    # to 2**53 - 1: it takes about 9e11 rows to get there, far more than SQLite is asked to hold.
    assert 9999 * 10**9 < 2**53 - 1
    client.put(_url(str(uuid.uuid4())), json=FIGURE | {"quantity": 2**60})  # refused now
    _fresh(client, FIGURE | {"quantity": 9999})
    summaries = client.get("/api/summaries").json()
    library = summaries["results"]["library"]
    assert library["status"] == "ok", library
    assert library["summary"]["metrics"]["by_kind"]["figure"]["preordered"] == 9999


def test_series_status_ignores_a_figure_in_the_same_series() -> None:
    from lifeboard.plugins.library.matching import series_status
    from lifeboard.plugins.library.models import LibraryItem

    now = datetime.now(UTC)

    def row(i: str, kind: str, index: str) -> LibraryItem:
        return LibraryItem(
            id=i, kind=kind, status="owned", title=SERIES, series=SERIES, series_index=index,
            created_at=now, updated_at=now, received_at=now,
        )  # fmt: skip

    status = series_status([row("b", "book", "1"), row("f", "figure", "2")], SERIES)
    assert status.owned_volumes == [1]


ODD_FIGURE = {
    "ordered_at": "2026-12-01",
    "deposit": 3000,
    "payment_due": "0001-01-05",
    "release_first": "0001-01",
}


def _store(library_session: Session, item_id: str, **kw: Any) -> None:
    from lifeboard.plugins.library.models import LibraryItem

    stamp = datetime(2026, 1, 1, 12, tzinfo=UTC)
    library_session.add(
        LibraryItem(
            id=item_id,
            status=kw.pop("status", "preordered"),
            created_at=stamp,
            updated_at=stamp,
            received_at=stamp,
            **kw,
        )
    )
    library_session.commit()


def _resend(client: TestClient, item_id: str, **changes: Any) -> dict[str, Any]:
    """What the client sends: the GET answer as a full body, one step newer."""
    got = client.get(_url(item_id)).json()
    body = {k: v for k, v in got.items() if k in LibraryItemIn.model_fields}
    return body | {"updated_at": T2} | changes


def test_one_odd_stored_date_keeps_the_other_attrs(client, library_session) -> None:
    item_id = str(uuid.uuid4())
    _store(
        library_session,
        item_id,
        kind="figure",
        title="x",
        release="0001-01",
        attrs=ODD_FIGURE,
        acquired_at=None,
    )
    got = client.get(_url(item_id)).json()
    assert got["attrs"]["deposit"] == 3000
    assert got["attrs"]["ordered_at"] == "2026-12-01"
    assert got["attrs"]["payment_due"] == "0001-01-05"
    assert got["release"] == "0001-01"
    # an edit of the notes, as the client sends it, and through sync, keeps every field
    r = client.put(_url(item_id), json=_resend(client, item_id, notes="n1"))
    assert r.status_code == 200, r.text
    assert r.json()["attrs"] == got["attrs"]
    assert r.json()["notes"] == "n1"
    status, _ = _sync(
        client,
        item_id,
        _resend(client, item_id, notes="n2") | {"updated_at": "2026-01-01T15:00:00Z"},
    )
    assert status == "applied"
    again = client.get(_url(item_id)).json()
    assert again["notes"] == "n2"
    assert again["attrs"] == got["attrs"]


def test_a_field_that_does_not_fit_drops_only_itself(client, library_session) -> None:
    item_id = str(uuid.uuid4())
    _store(
        library_session,
        item_id,
        kind="figure",
        title="x",
        attrs={"deposit": 3000, "ordered_at": "not a date", "maker": "m"},
    )
    attrs = client.get(_url(item_id)).json()["attrs"]
    assert attrs["deposit"] == 3000 and attrs["maker"] == "m" and attrs["ordered_at"] is None


def test_a_stored_year_one_acquired_at_can_be_edited(client, library_session) -> None:
    from datetime import date

    item_id = str(uuid.uuid4())
    _store(
        library_session, item_id, kind="book", title="b", status="owned", acquired_at=date(1, 1, 1)
    )
    assert client.get(_url(item_id)).json()["acquired_at"] == "0001-01-01"
    r = client.put(_url(item_id), json=_resend(client, item_id, notes="n1"))
    assert r.status_code == 200, r.text
    status, _ = _sync(
        client,
        item_id,
        _resend(client, item_id, notes="n2") | {"updated_at": "2026-01-01T15:00:00Z"},
    )
    assert status == "applied"
    assert client.get(_url(item_id)).json()["notes"] == "n2"


def test_changing_a_date_to_year_one_is_still_refused(client, library_session) -> None:
    from datetime import date

    item_id = str(uuid.uuid4())
    _store(
        library_session,
        item_id,
        kind="figure",
        title="x",
        acquired_at=date(1, 1, 1),
        attrs=ODD_FIGURE,
    )
    for change in (
        {"acquired_at": "0001-01-02"},
        {"release": "0001-02"},
        {"attrs": ODD_FIGURE | {"payment_due": "0001-01-06"}},
        {"attrs": ODD_FIGURE | {"ordered_at": "0001-01-01"}},
        {"attrs": ODD_FIGURE | {"release_first": "0001-02"}},
    ):
        r = client.put(_url(item_id), json=_resend(client, item_id, **change))
        assert r.status_code == 422, change
        assert "1900" in r.json()["detail"] and "2999" in r.json()["detail"]
        status, _ = _sync(client, item_id, _resend(client, item_id, **change))
        assert status == "refused", change
    # the odd values untouched are fine, even when another date moves to a good year
    r = client.put(
        _url(item_id),
        json=_resend(client, item_id, attrs=ODD_FIGURE | {"paid_at": "2027-01-01"}),
    )
    assert r.status_code == 200, r.text


def test_a_new_row_is_bound_on_everything(client) -> None:
    for make in ({"acquired_at": "3000-01-01"}, {"attrs": {"payment_due": "3000-01-01"}}):
        r = client.put(_url(str(uuid.uuid4())), json=FIGURE | make)
        assert r.status_code == 422
        assert "attrs" in r.json()["detail"] or "acquired_at" in r.json()["detail"]


@pytest.mark.parametrize("junk", [5, [1, 2], "str"])
@pytest.mark.parametrize("kind", ["book", "figure"])
def test_stored_attrs_that_are_not_an_object_are_empty(client, library_session, kind, junk) -> None:
    import asyncio

    from lifeboard.core.plugin import Ctx, DateRange
    from lifeboard.core.settings import get_settings
    from lifeboard.plugins.library.summary import summary

    item_id = str(uuid.uuid4())
    _store(library_session, item_id, kind=kind, title="x", attrs=junk)
    listed = client.get("/api/library/items")
    assert listed.status_code == 200, listed.text
    assert client.get(_url(item_id)).status_code == 200
    end = datetime(2027, 1, 1, tzinfo=UTC)
    result = asyncio.run(
        summary(
            Ctx(session=library_session, settings=get_settings()),
            DateRange(start=end - timedelta(days=7), end=end),
        )
    )
    assert result is not None
    r = client.put(_url(item_id), json=_resend(client, item_id, notes="n1"))
    assert r.status_code == 200, r.text
    status, _ = _sync(
        client,
        item_id,
        _resend(client, item_id, notes="n2") | {"updated_at": "2026-01-01T15:00:00Z"},
    )
    assert status == "applied"
    assert client.get(_url(item_id)).json()["notes"] == "n2"


def test_a_stored_odd_release_does_not_lock_the_row(client, library_session) -> None:
    item_id = str(uuid.uuid4())
    _store(
        library_session,
        item_id,
        kind="figure",
        title="x",
        release="x",
        attrs={"release_first": "soon"},
    )
    r = client.put(_url(item_id), json=_resend(client, item_id, notes="n1"))
    assert r.status_code == 200, r.text
    assert r.json()["release"] == "x"
    assert r.json()["attrs"]["release_first"] == "soon"
    status, _ = _sync(
        client,
        item_id,
        _resend(client, item_id, notes="n2") | {"updated_at": "2026-01-01T15:00:00Z"},
    )
    assert status == "applied"
    for change in (
        {"release": "y"},
        {"attrs": {"release_first": "later"}},
        {"release": "2027 spring"},
    ):
        newer = {"updated_at": "2026-01-01T18:00:00Z"}
        r = client.put(_url(item_id), json=_resend(client, item_id, **change) | newer)
        assert r.status_code == 422, change
        assert _sync(client, item_id, _resend(client, item_id, **change) | newer)[0] == "refused"
    r = client.put(
        _url(item_id),
        json=_resend(client, item_id, release="2027-03") | {"updated_at": "2026-01-01T18:00:00Z"},
    )
    assert r.status_code == 200, r.text
