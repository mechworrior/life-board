"""M5's done-when: an MCP client asks "do I already own X?" and gets the right answer."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from mcp.client.client import Client
from sqlmodel import Session, select

from lifeboard.main import create_app
from lifeboard.plugins.library.fts import index_item
from lifeboard.plugins.library.matching import Verdict, check_owned
from lifeboard.plugins.library.models import LibraryItem, LibraryLookupCache
from lifeboard.plugins.library.ndl import NdlClient, get_ndl_client
from tests.clients import auth_client
from tests.mcp_client import call, error_text, mcp_client, rpc, serve, with_sdk_client

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
SERIES = "シャングリラ・フロンティア"
REGULAR, EXPANSION = "9784065390924", "9784065411100"  # vol. 24, and its special edition
UNKNOWN = "9784101010014"


@pytest.fixture
def add(library_session: Session) -> Callable[..., None]:
    def add(id: str, age: int = 0, **fields: Any) -> None:
        """An item added `age` minutes before NOW."""
        at = NOW - timedelta(minutes=age)
        times = {"created_at": at, "updated_at": at, "received_at": at}
        item = LibraryItem(**{"id": id, "status": "owned", **times, **fields})
        library_session.add(item)
        library_session.flush()
        index_item(library_session, item)
        library_session.commit()

    return add


@pytest.fixture
def shelf(add: Callable[..., None], library_session: Session, ndl_xml) -> None:
    v23 = {"title": f"{SERIES} 23", "series": SERIES, "series_index": "23"}
    v24 = {"title": f"{SERIES} 24", "series": SERIES, "series_index": "24"}
    add("v23", 3, status="lent", lent_to="Ken", **v23)
    add("v24", 2, isbn13=REGULAR, creators=[{"name": "不二涼介"}], **v24)
    add("dune", 1, title="Dune", status="wishlist")
    add("old", 0, title="Deleted book", deleted_at=NOW)
    library_session.add(
        LibraryLookupCache(
            isbn13=EXPANSION, source="ndl", status="found", raw=ndl_xml(EXPANSION), fetched_at=NOW
        )
    )
    library_session.commit()


@pytest.fixture
def client(shelf: None) -> Iterator[TestClient]:
    with mcp_client(create_app()) as client:
        yield client


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_do_i_already_own_this(shelf: None, mode: str) -> None:
    questions = {
        f"Do I own {SERIES} 24?": {"title": f"{SERIES} 24"},
        "Do I own this one (the regular edition's barcode)?": {"isbn": REGULAR},
        "Do I own this one (the special edition's barcode)?": {"isbn": EXPANSION},
        "Do I own volume 23?": {"title": SERIES, "volume": 23},
        "Do I own volume 24 of the series?": {"series": SERIES, "volume": 24},
        "Do I own volume 25 of the series?": {"series": SERIES, "volume": 25},
        "Do I own Dune?": {"title": "Dune"},
        "Do I own the series?": {"title": SERIES},
        f"Do I own {SERIES} 25?": {"title": f"{SERIES} 25"},
        "Do I own Neuromancer?": {"title": "Neuromancer"},
    }

    async def ask(client: Client) -> list[tuple[str, list[str]]]:
        assert "library_check_owned" in {t.name for t in (await client.list_tools()).tools}
        answers = []
        for arguments in questions.values():
            result = await client.call_tool("library_check_owned", arguments)
            assert not result.is_error, result
            answer = result.structured_content
            answers.append((answer["verdict"], answer["matches"]))
        return answers

    with serve(create_app()) as url:
        assert with_sdk_client(url, ask, mode) == [
            ("owned", ["v24"]),
            ("owned", ["v24"]),
            ("different_edition", ["v24"]),
            ("lent", ["v23"]),
            ("owned", ["v24"]),
            ("not_found", []),
            ("wishlist", ["dune"]),
            ("maybe", ["v24", "v23"]),
            ("not_found", []),
            ("not_found", []),
        ]


def test_the_tools_explain_themselves(client: TestClient) -> None:
    tools = {t["name"]: t for t in rpc(client, "tools/list")["result"]["tools"]}
    for name in ("library_check_owned", "library_series_status", "get_entries"):
        for argument, schema in tools[name]["inputSchema"]["properties"].items():
            assert schema.get("description"), f"{name}: {argument}"
    for word in (*get_args(Verdict), "lookup_unavailable"):
        assert word in tools["library_check_owned"]["description"]
    # Not only books: the descriptions and argument texts name figures, goods and the JAN.
    for name in ("library_check_owned", "library_collection_stats"):
        assert "figure" in tools[name]["description"], name
    assert "goods" in tools["library_check_owned"]["description"]
    check = tools["library_check_owned"]["inputSchema"]["properties"]
    assert {"jan", "kind"} <= set(check)
    assert check["kind"]["anyOf"][0]["enum"] == ["book", "figure", "goods"]
    assert "library_collection_stats" in tools


def test_check_owned_describes_the_match(client: TestClient) -> None:
    result = call(client, "library_check_owned", {"title": f"{SERIES} 23"})
    assert result["structuredContent"]["items"] == [
        {
            "id": "v23",
            "title": f"{SERIES} 23",
            "kind": "book",
            "status": "lent",
            "franchise": None,
            "series": SERIES,
            "volume": "23",
            "creators": [],
            "isbn13": None,
            "jan": None,
            "lent_to": "Ken",
        }
    ]


def test_details_known_only_from_the_lookup_are_given(
    client: TestClient, add: Callable[..., None]
) -> None:
    looked_up = {
        "title": "Scanned",
        "subtitle": "A subtitle",
        "series": "Scans",
        "series_index": "9",
        "creators": [{"name": "Ann Author"}],
    }
    add("scan", -1, isbn13=UNKNOWN, lookup_metadata=looked_up)
    facts = {
        "kind": "book",
        "status": "owned",
        "franchise": None,
        "series": "Scans",
        "volume": "9",
        "creators": ["Ann Author"],
        "isbn13": UNKNOWN,
        "jan": None,
        "lent_to": None,
    }
    [item] = call(client, "library_check_owned", {"title": "Scanned"})["structuredContent"]["items"]
    assert item == {"id": "scan", "title": "Scanned", **facts}
    [entry] = _entries(client, limit=1)["entries"]
    assert (entry["title"], entry["detail"], entry["data"]) == ("Scanned", "A subtitle", facts)


def test_check_owned_agrees_with_the_http_route(client: TestClient, make_ndl_client) -> None:
    app = create_app()
    app.dependency_overrides[get_ndl_client] = lambda: make_ndl_client()
    http = auth_client(app)
    for query in (
        {"title": f"{SERIES} 24"},
        {"isbn": EXPANSION},
        {"title": SERIES},
        {"title": "nope"},
    ):
        route = http.get("/api/library/check-owned", params=query).json()
        tool = call(client, "library_check_owned", query)["structuredContent"]
        assert tool["verdict"] == route["verdict"]
        assert tool["matches"] == [i["id"] for i in route["items"]]
        assert tool["lookup_unavailable"] == route["lookup_unavailable"]


def test_check_owned_says_when_an_isbn_has_no_cached_lookup(
    client: TestClient, add: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    add("sold", status="gone", title="Sold", isbn13=UNKNOWN)  # not a copy that answers

    async def fetch(*_: Any) -> str:
        raise AssertionError("a tool must not use the network")

    monkeypatch.setattr(NdlClient, "fetch_isbn", fetch)

    def ask(**arguments: Any) -> tuple[str, bool]:
        answer = call(client, "library_check_owned", arguments)["structuredContent"]
        return answer["verdict"], answer["lookup_unavailable"]

    assert ask(isbn=UNKNOWN) == ("not_found", True)
    assert ask(isbn=UNKNOWN, title="Nope") == ("not_found", True)
    assert ask(isbn=UNKNOWN, series=SERIES, volume=24) == ("different_edition", False)
    assert ask(isbn=REGULAR) == ("owned", False)  # nothing to look up
    assert ask(isbn=EXPANSION) == ("different_edition", False)  # cached
    assert ask(title="Nope") == ("not_found", False)
    assert check_owned([], title="Nope").lookup_unavailable is False  # left no trace


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        # Not looked up: a volume names no book, and a series does not say which volume it is.
        ({"isbn": UNKNOWN, "volume": 24}, ("not_found", [], True)),
        ({"isbn": UNKNOWN, "volume": 24, "creator": "不二涼介"}, ("not_found", [], True)),
        ({"isbn": UNKNOWN, "series": SERIES}, ("not_found", [], True)),
        ({"isbn": UNKNOWN, "series": SERIES, "volume": " "}, ("not_found", [], True)),
        ({"isbn": UNKNOWN, "series": SERIES, "volume": 24}, ("different_edition", ["v24"], False)),
        ({"isbn": UNKNOWN, "title": SERIES, "volume": 24}, ("different_edition", ["v24"], False)),
        # Looked up: the record says which series, and which volume if the caller did not.
        ({"isbn": EXPANSION, "volume": 24}, ("different_edition", ["v24"], False)),
        ({"isbn": EXPANSION, "volume": "第24巻"}, ("different_edition", ["v24"], False)),
        ({"isbn": EXPANSION, "volume": " "}, ("different_edition", ["v24"], False)),
        ({"isbn": EXPANSION, "series": SERIES}, ("different_edition", ["v24"], False)),
        ({"isbn": EXPANSION, "series": "Shangri-La"}, ("different_edition", ["v24"], False)),
        # The ISBN of a copy decides, whatever else is given.
        ({"isbn": REGULAR, "volume": 7}, ("owned", ["v24"], False)),
    ],
)
def test_check_owned_isbn_with_a_volume_or_series(
    client: TestClient, add: Callable[..., None], arguments: dict, expected: tuple
) -> None:
    add("other24", title="ONE PIECE 24", series="ONE PIECE", series_index="24")
    add("other7", title="ONE PIECE 7", series="ONE PIECE", series_index="7")
    answer = call(client, "library_check_owned", arguments)["structuredContent"]
    assert (answer["verdict"], answer["matches"], answer["lookup_unavailable"]) == expected


def test_check_owned_finds_the_series_under_the_callers_name(
    client: TestClient, add: Callable[..., None], library_session: Session
) -> None:
    copy = library_session.get(LibraryItem, "v24")
    assert copy
    copy.title = copy.series = "Shangri-La Frontier"
    library_session.commit()
    asked = {"isbn": EXPANSION, "series": "Shangri-La Frontier"}
    answer = call(client, "library_check_owned", asked)["structuredContent"]
    assert (answer["verdict"], answer["matches"]) == ("different_edition", ["v24"])


def test_check_owned_refuses_a_volume_the_isbn_contradicts(client: TestClient) -> None:
    for more in ({}, {"series": SERIES}, {"title": SERIES}):
        asked = {"isbn": EXPANSION, "volume": 23, **more}
        assert "this isbn is volume 24" in error_text(call(client, "library_check_owned", asked))


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"isbn": "123"}, "invalid ISBN"),
        ({}, "isbn"),
        ({"title": " ", "isbn": ""}, "isbn"),
        ({"name": "Dune"}, "unknown argument 'name'"),
        ({"title": 5}, "title: "),
    ],
)
def test_check_owned_bad_input(client: TestClient, arguments: dict, message: str) -> None:
    assert message in error_text(call(client, "library_check_owned", arguments))


def test_series_status(client: TestClient) -> None:
    answer = call(client, "library_series_status", {"series": SERIES})["structuredContent"]
    assert (answer["owned_volumes"], answer["highest"]) == ([23, 24], 24)
    assert answer["gaps"] == list(range(1, 23))
    assert "series: " in error_text(call(client, "library_series_status"))
    error_text(call(client, "library_series_status", {"series": " "}))


def _entries(client: TestClient, **arguments: Any) -> dict[str, Any]:
    result = call(client, "get_entries", {"plugin": "library", **arguments})
    assert not result.get("isError"), result
    return result["structuredContent"]


def _ids(page: dict[str, Any]) -> list[str]:
    return [e["id"] for e in page["entries"]]


def test_entries_newest_first_without_deleted(client: TestClient) -> None:
    page = _entries(client)
    assert _ids(page) == ["dune", "v24", "v23"]
    assert page["next_cursor"] is None
    assert page["entries"][1] == {
        "id": "v24",
        "title": f"{SERIES} 24",
        "detail": None,
        "timestamp": "2026-01-01T11:58:00Z",
        "data": {
            "kind": "book",
            "status": "owned",
            "franchise": None,
            "series": SERIES,
            "volume": "24",
            "creators": ["不二涼介"],
            "isbn13": REGULAR,
            "jan": None,
            "lent_to": None,
        },
    }
    assert page["entries"][2]["data"]["lent_to"] == "Ken"


def test_entries_search_as_the_library_page_does(client: TestClient) -> None:
    assert _ids(_entries(client, q="シャングリラフロンティア")) == ["v24", "v23"]  # normalized
    assert _ids(_entries(client, q="DU")) == ["dune"]  # under three letters
    assert _ids(_entries(client, q="Deleted")) == []
    assert _ids(_entries(client, q=" ")) == ["dune", "v24", "v23"]
    assert _ids(_entries(client, q='"*')) == []


def test_entries_range_is_inclusive(client: TestClient) -> None:
    window = {"start": "2026-01-01T11:57:00Z", "end": "2026-01-01T20:58:00+09:00"}
    assert _ids(_entries(client, **window)) == ["v24", "v23"]
    assert _ids(_entries(client, start="2026-01-01T11:58:00Z")) == ["dune", "v24"]
    assert _ids(_entries(client, end="2026-01-01T11:58:00Z")) == ["v24", "v23"]


def test_entries_refuse_a_nul_in_the_search(client: TestClient) -> None:
    assert "NUL" in error_text(call(client, "get_entries", {"plugin": "library", "q": "du\0x"}))


def test_entries_pages_neither_repeat_nor_skip(client: TestClient) -> None:
    pages = [_entries(client, limit=1)]
    while cursor := pages[-1]["next_cursor"]:
        pages.append(_entries(client, limit=1, cursor=cursor))
    assert [_ids(p) for p in pages] == [["dune"], ["v24"], ["v23"]]


def test_entries_pages_are_stable_while_rows_change(
    client: TestClient, add: Callable[..., None], library_session: Session
) -> None:
    for n in range(5):
        add(f"same-{n}", 10, title=f"Same minute {n}")
    first = _entries(client, limit=4)
    assert _ids(first) == ["dune", "v24", "v23", "same-4"]

    add("new", -5, title="Added meanwhile")
    edited, seen = (library_session.get(LibraryItem, f"same-{n}") for n in (2, 4))
    assert edited and seen
    edited.title, edited.updated_at = "Edited meanwhile", NOW + timedelta(days=1)
    seen.deleted_at = NOW  # the one the cursor points at
    library_session.commit()

    second = _entries(client, limit=4, cursor=first["next_cursor"])
    assert _ids(second) == ["same-3", "same-2", "same-1", "same-0"]
    assert second["next_cursor"] is None  # exactly full, and nothing after it


# ---- figures and goods ----

FRIEREN = "4900000000023"  # valid JANs
FERN = "4900000000030"
OTHER = "4900000000047"


@pytest.fixture
def collection(add: Callable[..., None]) -> None:
    add(
        "fig",
        5,
        kind="figure",
        title="フリーレン 1/7",
        jan=FRIEREN,
        franchise="葬送のフリーレン",
        price_paid=15000,
        acquired_at=datetime(2025, 5, 1, tzinfo=UTC).date(),
        attrs={"maker": "Good Smile"},
    )
    add(
        "bdg",
        6,
        kind="goods",
        title="フェルン 缶バッジ",
        jan=FERN,
        franchise="葬送のフリーレン",
        quantity=3,
        price_paid=1500,
        acquired_at=datetime(2026, 1, 5, tzinfo=UTC).date(),
    )
    add(
        "pre",
        7,
        kind="figure",
        status="preordered",
        title="シュタルク 1/7",
        price_paid=3000,
        franchise="葬送のフリーレン",
        release="2027-03",
    )
    add(
        "lost", 8, kind="figure", status="cancelled", title="没", franchise="Other", price_paid=2000
    )
    add("wish", 9, kind="goods", status="wishlist", title="ヒンメル", quantity=2)
    add("free", 10, kind="goods", title="Freebie", franchise="Other")
    add("sold", 11, title="Old book", status="gone", price_paid=500)


def test_check_owned_by_jan_and_kind(client: TestClient, collection: None) -> None:
    def ask(**arguments: Any) -> tuple[str, list[str]]:
        answer = call(client, "library_check_owned", arguments)["structuredContent"]
        return answer["verdict"], answer["matches"]

    assert ask(jan=FRIEREN) == ("owned", ["fig"])
    assert ask(jan=f" {FRIEREN} ", kind="figure") == ("owned", ["fig"])
    assert ask(jan=FERN, kind="goods") == ("owned", ["bdg"])
    assert ask(jan=OTHER) == ("not_found", [])
    assert ask(title="フリーレン 1/7", kind="figure") == ("owned", ["fig"])
    assert ask(title="シュタルク 1/7", kind="figure") == ("preordered", ["pre"])
    assert ask(title="フリーレン 1/7") == ("not_found", [])  # no kind: books only
    # The title of a row whose JAN is another one: maybe, never owned (issue 27).
    assert ask(title="フリーレン 1/7", kind="figure", jan=OTHER) == ("maybe", ["fig"])
    # A book question still finds books.
    assert ask(title="Old book") == ("not_found", [])
    items = call(client, "library_check_owned", {"jan": FRIEREN})["structuredContent"]["items"]
    assert items == [
        {
            "id": "fig",
            "title": "フリーレン 1/7",
            "kind": "figure",
            "status": "owned",
            "franchise": "葬送のフリーレン",
            "series": None,
            "volume": None,
            "creators": [],
            "isbn13": None,
            "jan": FRIEREN,
            "lent_to": None,
        }
    ]


def test_check_owned_agrees_with_the_http_route_for_figures(
    client: TestClient, collection: None, make_ndl_client
) -> None:
    app = create_app()
    app.dependency_overrides[get_ndl_client] = lambda: make_ndl_client()
    http = auth_client(app)
    for query in (
        {"jan": FRIEREN},
        {"jan": FERN, "kind": "goods"},
        {"jan": OTHER},
        {"title": "フリーレン 1/7", "kind": "figure"},
        {"title": "フリーレン 1/7", "kind": "figure", "jan": OTHER},
        {"title": "フリーレン 1/7", "kind": "goods"},
    ):
        route = http.get("/api/library/check-owned", params=query).json()
        tool = call(client, "library_check_owned", query)["structuredContent"]
        assert (tool["verdict"], tool["matches"]) == (
            route["verdict"],
            [i["id"] for i in route["items"]],
        ), query


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"jan": "4900000000024"}, "invalid JAN"),
        ({"jan": "123"}, "invalid JAN"),
        ({"kind": "figure"}, "needs a jan or a title"),
        ({"kind": "goods", "title": " "}, "needs a jan or a title"),
        ({"kind": "figure", "title": "x", "creator": "y"}, "are a book's"),
        ({"kind": "goods", "title": "x", "volume": 3}, "are a book's"),
        ({"kind": "figure", "title": "x", "isbn": REGULAR}, "are a book's"),
        ({"kind": "book", "jan": FRIEREN}, "jan is for figures and goods"),
        ({"title": "x", "isbn": REGULAR, "jan": FRIEREN}, "jan is for figures and goods"),
        ({"kind": "movie", "title": "x"}, "kind: "),
        ({"jans": FRIEREN}, "unknown argument 'jans'"),
    ],
)
def test_check_owned_figure_bad_input(client: TestClient, arguments: dict, message: str) -> None:
    assert message in error_text(call(client, "library_check_owned", arguments))


def test_the_book_tool_calls_still_answer_as_before(client: TestClient) -> None:
    answer = call(client, "library_check_owned", {"title": "Dune", "kind": "book"})
    assert answer["structuredContent"]["verdict"] == "wishlist"


def _stats(client: TestClient, **arguments: Any) -> dict[str, Any]:
    result = call(client, "library_collection_stats", arguments)
    assert not result.get("isError"), result
    return result["structuredContent"]


def _by(groups: list[dict[str, Any]]) -> dict[str, tuple[int, int, int, int]]:
    return {g["name"]: (g["owned"], g["preordered"], g["wishlist"], g["spent"]) for g in groups}


def test_collection_stats(client: TestClient, collection: None) -> None:
    stats = _stats(client)
    # The shelf fixture's books: v23 lent, v24 owned (no price), dune a wish, one deleted.
    assert _by(stats["by_kind"]) == {
        "book": (2, 0, 1, 500),  # v23, v24; dune; "old" is gone but was paid for
        "figure": (1, 1, 0, 15000 + 3000 + 2000),  # the cancelled one costs its price only
        "goods": (3 + 1, 0, 2, 1500),
    }
    assert stats["total"] == {
        "name": "all",
        "owned": 2 + 1 + 4,
        "preordered": 1,
        "wishlist": 3,
        "spent": 500 + 20000 + 1500,
    }
    assert _by(stats["by_franchise"])["葬送のフリーレン"] == (4, 1, 0, 19500)
    assert _by(stats["by_franchise"])["Other"] == (1, 0, 0, 2000)
    assert list(_by(stats["by_franchise"]))[0] == "葬送のフリーレン"  # most spent first
    assert "(none)" in _by(stats["by_franchise"])
    years = _by(stats["by_year"])
    assert years["2025"][3] == 15000 and years["2026"][3] == 1500 + 3000 + 2000 + 500
    assert list(years) == sorted(years)
    # No price: v23, v24 (owned or lent), the freebie.
    assert stats["unpriced"] == 3
    assert stats["franchises_not_shown"] == 0


def test_collection_stats_for_one_kind(client: TestClient, collection: None) -> None:
    stats = _stats(client, kind="figure")
    assert [g["name"] for g in stats["by_kind"]] == ["figure"]
    assert stats["total"]["spent"] == 20000
    assert stats["total"]["owned"] == 1
    assert set(_by(stats["by_franchise"])) == {"葬送のフリーレン", "Other"}
    assert "kind: " in error_text(call(client, "library_collection_stats", {"kind": "movie"}))
    assert "unknown argument" in error_text(
        call(client, "library_collection_stats", {"franchise": "x"})
    )


def test_collection_stats_cap_the_franchises_and_ignore_deleted(
    client: TestClient, add: Callable[..., None]
) -> None:
    for n in range(55):
        add(f"f{n}", n, kind="goods", title=f"G{n}", franchise=f"F{n:02}", price_paid=n)
    add("dead", 0, kind="goods", title="Dead", franchise="Ghost", price_paid=9999, deleted_at=NOW)
    stats = _stats(client)
    assert len(stats["by_franchise"]) == 50
    assert stats["franchises_not_shown"] == 6  # 55, and "(none)" for the shelf
    assert "Ghost" not in {g["name"] for g in stats["by_franchise"]}
    assert stats["by_franchise"][0]["name"] == "F54"


def test_the_stats_tool_only_reads(client: TestClient, library_session: Session) -> None:
    before = library_session.exec(select(LibraryItem)).all()
    _stats(client)
    assert library_session.exec(select(LibraryItem)).all() == before


def test_entries_list_figures_and_goods_with_their_facts(
    client: TestClient, collection: None
) -> None:
    page = _entries(client, limit=100)
    by_id = {e["id"]: e for e in page["entries"]}
    assert {"fig", "bdg", "pre", "lost", "wish", "free"} <= set(by_id)
    assert by_id["fig"]["data"] | {} == {
        "kind": "figure",
        "status": "owned",
        "franchise": "葬送のフリーレン",
        "series": None,
        "volume": None,
        "creators": [],
        "isbn13": None,
        "jan": FRIEREN,
        "lent_to": None,
    }
    assert _ids(_entries(client, q="フリーレン")).count("fig") == 1
