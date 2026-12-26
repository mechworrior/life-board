"""Step 6 of docs/plugins/ani-colle.md: the export files and the numbers of the Spend view."""

import csv
import io
import random
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from lifeboard.main import create_app
from lifeboard.plugins.library.export import (
    ATTR_PREFIX,
    COLUMNS,
    CORE_COLUMNS,
    EXPORT_VERSION,
    safe_cell,
)
from lifeboard.plugins.library.models import (
    BookAttrs,
    FigureAttrs,
    GoodsAttrs,
    LibraryItem,
    LibraryItemIn,
)
from tests.clients import anon_client, auth_client
from tests.library.test_library_collectibles import FIGURE, GOODS
from tests.mcp_client import call, mcp_client

T0 = "2026-01-01T12:00:00Z"
C1, C2, C3 = (str(uuid.UUID(int=n)) for n in (1, 2, 3))
BOOK = {
    "kind": "book",
    "status": "owned",
    "title": "シャングリラ・フロンティア 24",
    "subtitle": "副題",
    "title_yomi": "しゃんぐりら",
    "series": "シャングリラ・フロンティア",
    "series_index": "24",
    "edition": "特装版",
    "creators": [
        {"name": "硬梨菜", "yomi": "かたなし", "role": "著"},
        {"name": "不二涼介", "yomi": None, "role": None},
    ],
    "isbn13": "9784065390924",
    "franchise": None,
    "jan": None,
    "quantity": 1,
    "price_paid": 748,
    "shop": "書店",
    "release": None,
    "attrs": {"publisher": "講談社", "label": "KC", "list_price": 680, "ndc": "726.1"},
    "location": "棚B",
    "lent_to": None,
    "notes": 'memo, with "quotes"\nand a second line',
    "acquired_at": "2026-02-03",
    "collection_ids": [C1],
    "created_at": T0,
    "updated_at": T0,
    "deleted_at": None,
}
FIGURE = FIGURE | {"collection_ids": [C2]}
GOODS = GOODS | {"collection_ids": [C1, C2]}


@pytest.fixture
def client(library_session: Session) -> TestClient:
    return auth_client(create_app())


def _put(client: TestClient, body: dict[str, Any], **over: Any) -> str:
    item_id = str(uuid.uuid4())
    r = client.put(f"/api/library/items/{item_id}", json=body | over)
    assert r.status_code == 200, r.text
    return item_id


def _collections(client: TestClient) -> None:
    for cid, name, order in ((C1, "マンガ, 棚", 1), (C2, "Figures", 0)):
        r = client.put(
            f"/api/library/collections/{cid}",
            json={"name": name, "sort_order": order, "created_at": T0, "updated_at": T0},
        )
        assert r.status_code == 200, r.text


def _csv(client: TestClient, **params: Any) -> tuple[list[str], list[dict[str, str]]]:
    r = client.get("/api/library/export", params={"format": "csv", **params})
    assert r.status_code == 200, r.text
    assert r.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"), newline="")))
    return rows[0], [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]


def test_the_bodies_use_every_field() -> None:
    assert BOOK.keys() == LibraryItemIn.model_fields.keys()
    assert BOOK["attrs"].keys() < BookAttrs.model_fields.keys()


def test_the_json_has_every_field_that_can_be_written(client: TestClient) -> None:
    _collections(client)
    ids = {n: _put(client, b) for n, b in (("book", BOOK), ("figure", FIGURE), ("goods", GOODS))}
    r = client.get("/api/library/export", params={"format": "json"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    doc = r.json()
    assert doc["version"] == EXPORT_VERSION == 1
    assert doc["include_deleted"] is False
    datetime.fromisoformat(doc["exported_at"])
    assert {i["id"] for i in doc["items"]} == set(ids.values())
    by_id = {i["id"]: i for i in doc["items"]}
    for name, body in (("book", BOOK), ("figure", FIGURE), ("goods", GOODS)):
        row = by_id[ids[name]]
        # Every field a body can carry comes back the way it was written ...
        assert {k: row[k] for k in body if k != "attrs"} == {
            k: v for k, v in body.items() if k != "attrs"
        }
        assert {k: row["attrs"][k] for k in body["attrs"]} == body["attrs"]
        # ... and the row carries the rest of its columns too.
        assert {"id", "received_at", "lent_at", "metadata", "metadata_pending"} <= row.keys()
    # Every attrs key of the kind is there, written or not.
    assert by_id[ids["figure"]]["attrs"].keys() == FigureAttrs.model_fields.keys()
    assert by_id[ids["goods"]]["attrs"].keys() == GoodsAttrs.model_fields.keys()
    assert [(c["id"], c["name"]) for c in doc["collections"]] == [
        (C2, "Figures"),
        (C1, "マンガ, 棚"),
    ]
    # The same bytes decode as UTF-8 with the text unescaped (readable in an editor).
    assert "フリーレン" in r.content.decode("utf-8")


def test_the_json_reads_back_as_the_api_shape(client: TestClient) -> None:
    item_id = _put(client, FIGURE)
    doc = client.get("/api/library/export").json()  # json is the default
    stored = doc["items"][0].pop("stored_attrs")
    assert doc["items"][0].pop("damaged") is False
    assert doc["items"][0].pop("photos") == []  # the photo rows are the export's addition
    assert doc["items"] == [client.get(f"/api/library/items/{item_id}").json()]
    assert stored == FIGURE["attrs"]


def test_the_csv_parses_back_to_the_same_scalars(client: TestClient) -> None:
    _collections(client)
    ids = {n: _put(client, b) for n, b in (("book", BOOK), ("figure", FIGURE), ("goods", GOODS))}
    header, rows = _csv(client)
    assert header == COLUMNS
    assert header[: len(CORE_COLUMNS)] == CORE_COLUMNS
    assert all(c.startswith(ATTR_PREFIX) for c in header[len(CORE_COLUMNS) :])
    by_id = {r["id"]: r for r in rows}
    assert set(by_id) == set(ids.values())
    scalars = [
        *("kind", "status", "title", "subtitle", "title_yomi", "series", "series_index"),
        *("edition", "isbn13", "franchise", "jan", "quantity", "price_paid", "shop", "release"),
        *("location", "lent_to", "notes", "acquired_at"),
    ]
    for name, body in (("book", BOOK), ("figure", FIGURE), ("goods", GOODS)):
        row = by_id[ids[name]]
        for field in scalars:
            want = body[field]
            assert row[field] == ("" if want is None else str(want)), (name, field)
        for key, want in body["attrs"].items():
            got = row[ATTR_PREFIX + key]
            if isinstance(want, list):
                assert got == " / ".join(want), key
            elif isinstance(want, bool):
                assert got == str(want).lower(), key
            else:
                assert got == ("" if want is None else str(want)), key
    # A list column is joined, creators by name, collections by name.
    assert by_id[ids["book"]]["creators"] == "硬梨菜 / 不二涼介"
    assert by_id[ids["book"]]["collections"] == "マンガ, 棚"
    assert by_id[ids["figure"]]["attrs.characters"] == "フリーレン / フェルン"
    # A column of another kind is empty.
    assert by_id[ids["book"]]["attrs.maker"] == ""
    assert by_id[ids["goods"]]["attrs.scale"] == ""


def test_the_csv_is_the_same_whatever_the_order_of_writing(client: TestClient) -> None:
    for body in (FIGURE, BOOK, GOODS):
        _put(client, body)
    first = _csv(client)[0]
    _put(client, BOOK, title="another")
    assert _csv(client)[0] == first == COLUMNS


@pytest.mark.parametrize("lead", ["=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠"])
def test_a_cell_that_would_run_as_a_formula_is_quoted(client: TestClient, lead: str) -> None:
    payload = f'{lead}HYPERLINK("http://evil","x")'
    _put(
        client,
        FIGURE | {"attrs": FIGURE["attrs"] | {"maker": payload, "characters": [payload, "ok"]}},
        title=payload,
        notes=payload,
        shop=payload,
    )
    _, (row,) = _csv(client)
    for field in ("title", "notes", "shop", "attrs.maker"):
        assert row[field] == "'" + payload, field
    assert row["attrs.characters"] == "'" + payload + " / ok"
    # The JSON is data, not a sheet: it keeps the value as written.
    assert client.get("/api/library/export").json()["items"][0]["title"] == payload


def test_the_json_keeps_the_attrs_as_stored(client: TestClient, library_session: Session) -> None:
    item_id = _put(client, FIGURE)
    row = library_session.get(LibraryItem, item_id)
    assert row is not None
    row.attrs = dict(row.attrs) | {"mystery": {"deep": [1, 2]}, "maker": 5}
    library_session.add(row)
    library_session.commit()
    item = client.get("/api/library/export").json()["items"][0]
    assert item["stored_attrs"]["mystery"] == {"deep": [1, 2]}
    assert item["stored_attrs"]["maker"] == 5
    assert "mystery" not in item["attrs"]


DAMAGE: list[dict[str, Any]] = [
    {"creators": "nobody"},
    {"creators": ["a", "b"]},
    {"creators": [{"yomi": "x"}]},
    {"creators": {"name": "x"}},
    {"collection_ids": "c1"},
    {"collection_ids": [1, 2]},
    {"collection_ids": None},
    {"lookup_metadata": ["not", "a", "dict"]},
    {"attrs": ["not", "a", "dict"]},
    {"attrs": {"characters": "str", "list_price": "x"}},
]


@pytest.mark.parametrize(
    "damage", DAMAGE, ids=lambda d: next(iter(d)) + str(next(iter(d.values())))
)
def test_a_row_damaged_by_a_direct_write_still_exports(
    client: TestClient, library_session: Session, damage: dict[str, Any]
) -> None:
    good = _put(client, BOOK)
    bad = _put(client, FIGURE)
    library_session.execute(text("PRAGMA foreign_keys=OFF"))
    row = library_session.get(LibraryItem, bad)
    assert row is not None
    for k, v in damage.items():
        setattr(row, k, v)
    library_session.add(row)
    library_session.commit()
    doc = client.get("/api/library/export")
    assert doc.status_code == 200, doc.text
    items = {i["id"]: i for i in doc.json()["items"]}
    assert set(items) == {good, bad}
    assert items[good]["damaged"] is False
    mine = items[bad]
    if mine["damaged"]:
        raw = mine["raw"]
        assert raw["title"] == FIGURE["title"]
        for k, v in damage.items():
            assert raw["metadata" if k == "lookup_metadata" else k] == v
    header, rows = _csv(client)
    assert header == COLUMNS
    assert {r["id"] for r in rows} == {good, bad}
    assert {r["id"]: r["damaged"] for r in rows}[good] == "false"
    assert {r["id"]: r["title"] for r in rows}[bad] == FIGURE["title"]


def test_safe_cell_leaves_other_text_alone() -> None:
    for text_ in ("Frieren", "1/7", "2027-03", " =a", "a=b", "", "'=x", "ー1"):
        assert safe_cell(text_) == text_
    assert safe_cell("=1+1") == "'=1+1"
    assert safe_cell("\nx") == "'\nx" and safe_cell("＝1") == "'＝1"
    assert safe_cell(None) == ""
    assert safe_cell(True) == "true"
    assert safe_cell(12000) == "12000"


def test_japanese_text_is_utf8_with_a_byte_order_mark(client: TestClient) -> None:
    _put(client, BOOK)
    r = client.get("/api/library/export", params={"format": "csv"})
    assert r.headers["content-type"] == "text/csv; charset=utf-8"
    assert r.content[:3] == b"\xef\xbb\xbf"
    assert "シャングリラ・フロンティア 24".encode() in r.content
    assert b"\xef\xbb\xbf" not in r.content[3:]
    assert r.content.count(b"\r\n") >= 2  # rows end CRLF, as Excel expects; the note's \n stays


def test_the_download_is_named_with_the_date(client: TestClient) -> None:
    today = datetime.now(UTC).date().isoformat()
    for fmt in ("csv", "json"):
        r = client.get("/api/library/export", params={"format": fmt})
        assert r.headers["content-disposition"] == f'attachment; filename="ani-colle-{today}.{fmt}"'
        assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("fmt", ["csv", "json"])
def test_deleted_rows_only_with_include_deleted(client: TestClient, fmt: str) -> None:
    _collections(client)
    live = _put(client, BOOK)
    gone = _put(client, GOODS, deleted_at="2026-01-02T00:00:00Z", updated_at="2026-01-02T00:00:00Z")
    client.put(
        f"/api/library/collections/{C3}",
        json={"name": "Dead", "created_at": T0, "updated_at": T0, "deleted_at": T0},
    )

    def ids(**params: Any) -> list[str]:
        if fmt == "csv":
            return [r["id"] for r in _csv(client, **params)[1]]
        doc = client.get("/api/library/export", params={"format": "json", **params}).json()
        return [i["id"] for i in doc["items"]]

    assert ids() == [live]
    assert ids(include_deleted=0) == [live]
    assert sorted(ids(include_deleted=1)) == sorted([live, gone])
    doc = client.get("/api/library/export", params={"include_deleted": 1}).json()
    assert doc["include_deleted"] is True
    assert {c["id"] for c in doc["collections"]} == {C1, C2, C3}
    assert C3 not in {c["id"] for c in client.get("/api/library/export").json()["collections"]}


def test_an_empty_library_exports(client: TestClient) -> None:
    header, rows = _csv(client)
    assert header == COLUMNS and rows == []
    doc = client.get("/api/library/export").json()
    assert doc["items"] == [] and doc["collections"] == [] and doc["version"] == 1


def test_the_export_changes_nothing(client: TestClient, library_session: Session) -> None:
    _collections(client)
    _put(client, FIGURE)

    def dump() -> list[Any]:
        library_session.expire_all()
        return [
            list(library_session.execute(text(f"SELECT * FROM {t} ORDER BY 1")))
            for t in ("library_items", "library_collections", "library_item_collections")
        ]

    before = dump()
    for fmt in ("csv", "json"):
        client.get("/api/library/export", params={"format": fmt, "include_deleted": 1})
    assert dump() == before


def test_a_bad_format_is_a_422_and_the_method_is_get_only(client: TestClient) -> None:
    assert client.get("/api/library/export", params={"format": "xml"}).status_code == 422
    assert client.post("/api/library/export").status_code == 405


def test_the_export_and_stats_need_a_session(library_session: Session) -> None:
    client = anon_client(create_app())
    for url in ("/api/library/export", "/api/library/export?format=csv", "/api/library/stats"):
        assert client.get(url).status_code == 401, url


def test_a_large_library_exports_without_a_5xx(
    library_session: Session, client: TestClient
) -> None:
    at = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        LibraryItem(
            id=str(uuid.uuid4()),
            kind=("book", "figure", "goods")[n % 3],
            status="owned",
            title=f"タイトル {n} =x",
            franchise=f"作品{n % 40}",
            price_paid=n,
            attrs={"characters": ["a", "b"], "maker": "m"} if n % 3 else {},
            created_at=at + timedelta(seconds=n),
            updated_at=at,
            received_at=at,
        )
        for n in range(6000)
    ]
    library_session.add_all(rows)
    library_session.commit()
    _, parsed = _csv(client)
    assert len(parsed) == 6000
    assert parsed[7]["title"] == "'タイトル 7 =x" or parsed[7]["title"].startswith("タイトル")
    assert len(client.get("/api/library/export").json()["items"]) == 6000


# ---- the Spend view reads the numbers of library_collection_stats


def _random_rows(rng: random.Random, count: int, franchises: int) -> list[LibraryItem]:
    kinds = ["book", "figure", "goods", "magazine"]
    statuses = ["owned", "wishlist", "lent", "gone", "preordered", "cancelled"]
    names = [None, "", "  "] + [f"作品{n}" for n in range(franchises)]
    rows = []
    for _ in range(count):
        made = datetime(rng.randint(2018, 2026), rng.randint(1, 12), rng.randint(1, 28), tzinfo=UTC)
        attrs = {}
        if rng.random() < 0.4:
            attrs["ordered_at"] = rng.choice(
                [date(rng.randint(2019, 2026), 3, 4).isoformat(), "not a date", 5]
            )
        rows.append(
            LibraryItem(
                id=str(uuid.uuid4()),
                kind=rng.choice(kinds),
                status=rng.choice(statuses),
                title="t",
                franchise=rng.choice(names),
                quantity=rng.randint(1, 5),
                price_paid=rng.choice([None, 0, rng.randint(1, 50000)]),
                acquired_at=rng.choice([None, date(rng.randint(2015, 2026), 6, 1)]),
                attrs=attrs,
                created_at=made,
                updated_at=made,
                received_at=made,
                deleted_at=made if rng.random() < 0.1 else None,
            )
        )
    return rows


@pytest.mark.parametrize("seed,franchises", [(1, 5), (2, 20), (3, 80)])
def test_the_spend_numbers_are_those_of_the_mcp_tool(
    library_session: Session, seed: int, franchises: int
) -> None:
    rng = random.Random(seed)
    library_session.add_all(_random_rows(rng, 300, franchises))
    library_session.commit()
    web = auth_client(create_app())
    with mcp_client(create_app()) as agent:
        for kind in (None, "book", "figure", "goods"):
            arguments = {} if kind is None else {"kind": kind}
            tool = call(agent, "library_collection_stats", arguments)["structuredContent"]
            r = web.get("/api/library/stats", params=arguments)
            assert r.status_code == 200, r.text
            assert r.json() == tool, kind
        if franchises > 50 and kind is None:  # the cap is the tool's too
            assert tool["franchises_not_shown"] > 0


def test_a_bad_kind_for_the_stats_is_a_422(client: TestClient) -> None:
    assert client.get("/api/library/stats", params={"kind": "magazine"}).status_code == 422
    empty = client.get("/api/library/stats").json()
    assert empty["total"]["spent"] == 0 and empty["unpriced"] == 0 and empty["by_year"] == []
