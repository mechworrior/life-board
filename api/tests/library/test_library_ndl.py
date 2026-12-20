import asyncio
import sqlite3
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from sqlmodel import select

from lifeboard.core.settings import get_settings
from lifeboard.plugins.library.fts import search_item_ids
from lifeboard.plugins.library.models import (
    Creator,
    LibraryItem,
    LibraryLookupCache,
)
from lifeboard.plugins.library.ndl import (
    lookup,
    new_http_client,
    parse_opensearch,
    retry_pending,
)

SHANGRILA = "9784065411100"
VOL22 = "9784065390924"
BOGUS = "9780000000002"
NONE = "9784999999903"
HOBONICHI = "9784344012516"


def test_parse_shangri_la_expansion_pass(ndl_xml) -> None:
    record = parse_opensearch(ndl_xml(SHANGRILA), SHANGRILA)
    assert record is not None
    f = record.fields
    assert f.title == "シャングリラフロンティア"
    assert f.subtitle == "クソゲーハンター、神ゲーに挑まんとす"
    assert f.series == "シャングリラフロンティア"
    assert f.series_index == "24"
    assert f.edition == "エキスパンションパス"
    assert f.title_yomi == "シャングリラ フロンティア"
    assert f.creators == [
        Creator(name="硬梨菜", yomi="カタリナ", role="原作"),
        Creator(name="不二涼介", yomi="フジ リョウスケ", role="漫画"),
    ]
    assert f.attrs.publisher == "講談社"
    assert f.attrs.label == "講談社キャラクターズA. 週刊少年マガジン. KC magazine"
    assert f.attrs.issued == "2025.10"
    assert f.attrs.format == "漫画"
    assert f.attrs.list_price == 1390
    assert f.attrs.ndc == "726.1"
    assert record.metadata["ndl_bib_id"] == "034351108"
    assert record.metadata["jpno"] == "24180280"
    assert record.metadata["link"] == "https://ndlsearch.ndl.go.jp/books/R100000002-I034351108"
    assert record.metadata["title"] == f.title
    assert record.metadata["creators"][0]["name"] == "硬梨菜"


def test_parse_without_transcriptions_keeps_names_without_yomi(ndl_xml) -> None:
    record = parse_opensearch(ndl_xml(VOL22), VOL22)
    assert record is not None
    assert record.fields.series == "シャングリラ・フロンティア"
    assert record.fields.series_index == "22"
    assert record.fields.edition is None
    assert record.fields.creators == [
        Creator(name="硬梨菜", yomi=None, role="原作"),
        Creator(name="不二涼介", yomi=None, role="漫画"),
    ]
    assert record.fields.attrs.label == "KCDX 週刊少年マガジン"
    assert record.fields.attrs.list_price == 720
    assert record.metadata["ndl_bib_id"] is None


def test_parse_only_item_matching_isbn_is_used(ndl_xml) -> None:
    record = parse_opensearch(ndl_xml(BOGUS), BOGUS)
    assert record is not None
    assert record.fields.title is not None
    assert record.fields.title.startswith("Radikalisasi Pancasila")
    assert record.fields.subtitle is not None
    assert record.fields.series is None
    assert record.fields.edition == "Cetakan 1"
    assert record.metadata["ndl_bib_id"] == "026794334"


def test_parse_error_isbn_is_ignored(ndl_xml) -> None:
    # 0-000-00000-0 only appears as dcndl:ErrorISBN on the first two items.
    assert parse_opensearch(ndl_xml(BOGUS), "9784434060229") is not None
    record = parse_opensearch(ndl_xml(BOGUS), BOGUS)
    assert record is not None
    assert record.metadata["ndl_bib_id"] == "026794334"


def test_parse_ndc9_fallback_and_shared_roles(ndl_xml) -> None:
    record = parse_opensearch(ndl_xml(BOGUS), HOBONICHI)
    assert record is not None
    assert record.fields.attrs.ndc == "002.7"
    assert record.fields.series_index == "2007"
    assert record.fields.series == "ほぼ日手帳の秘密"
    assert [c.role for c in record.fields.creators] == ["編著", "編著"]
    assert record.fields.creators[1].yomi == "ヤマダ ヒロコ"


def test_parse_zero_results(ndl_xml) -> None:
    assert parse_opensearch(ndl_xml(NONE), NONE) is None


def test_lookup_found_then_cache_hit_without_network(
    library_session, make_ndl_client, ndl_calls
) -> None:
    client = make_ndl_client()
    first = asyncio.run(lookup(library_session, client, SHANGRILA))
    assert first.status == "found"
    assert first.fields is not None
    assert first.fields.series_index == "24"
    cached = library_session.get(LibraryLookupCache, SHANGRILA)
    assert cached is not None
    assert cached.status == "found"
    assert cached.raw.startswith("<rss")
    second = asyncio.run(lookup(library_session, client, SHANGRILA))
    assert second.status == "found"
    assert second.metadata == first.metadata
    assert ndl_calls == [SHANGRILA]


def test_lookup_not_found_is_refetched(library_session, make_ndl_client, ndl_calls) -> None:
    client = make_ndl_client()
    for _ in range(2):
        result = asyncio.run(lookup(library_session, client, NONE))
        assert result.status == "not_found"
        assert result.fields is None
    assert ndl_calls == [NONE, NONE]
    cached = library_session.get(LibraryLookupCache, NONE)
    assert cached is not None
    assert cached.status == "not_found"


def test_lookup_network_error_is_unavailable_and_not_cached(
    library_session, make_ndl_client
) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    result = asyncio.run(lookup(library_session, make_ndl_client(boom), SHANGRILA))
    assert result.status == "unavailable"
    client = make_ndl_client(lambda request: httpx.Response(503))
    result = asyncio.run(lookup(library_session, client, NONE))
    assert result.status == "unavailable"
    assert library_session.exec(select(LibraryLookupCache)).all() == []


def _answer(total: str | None, items: str = "") -> str:
    count = "" if total is None else f"<o:totalResults>{total}</o:totalResults>"
    return (
        '<rss xmlns:o="http://a9.com/-/spec/opensearchrss/1.0/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcndl="http://ndl.go.jp/dcndl/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<channel>{count}{items}</channel></rss>"
    )


OTHER_BOOK = (
    "<item><dc:title>Other</dc:title>"
    f'<dc:identifier xsi:type="dcndl:ISBN">{SHANGRILA}</dc:identifier></item>'
)


def _raise(error: type[httpx.TransportError]):
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("down", request=request)

    return handler


UNCLEAR = {
    "connection": _raise(httpx.ConnectError),
    "timeout": _raise(httpx.ReadTimeout),
    "404": lambda _: httpx.Response(404),
    "500 with an empty result": lambda _: httpx.Response(500, text=_answer("0")),
    "empty": lambda _: httpx.Response(200, text=""),
    "not xml": lambda _: httpx.Response(200, text="<rss"),
    "a page": lambda _: httpx.Response(200, text="<html><body>Maintenance</body></html>"),
    "no channel": lambda _: httpx.Response(200, text="<rss/>"),
    "no count": lambda _: httpx.Response(200, text=_answer(None)),
    "blank count": lambda _: httpx.Response(200, text=_answer("")),
    "odd count": lambda _: httpx.Response(200, text=_answer("-1")),
    "results left out": lambda _: httpx.Response(200, text=_answer("2", OTHER_BOOK)),
}


@pytest.mark.parametrize("handler", UNCLEAR.values(), ids=UNCLEAR)
def test_an_unclear_answer_is_not_a_not_found(library_session, make_ndl_client, handler) -> None:
    library_session.add(_item("a", NONE))
    library_session.commit()
    client = make_ndl_client(handler)
    assert asyncio.run(lookup(library_session, client, NONE)).status == "unavailable"
    assert library_session.exec(select(LibraryLookupCache)).all() == []
    assert asyncio.run(retry_pending(library_session, client)) == 0
    a = library_session.get(LibraryItem, "a", populate_existing=True)
    assert (a.metadata_pending, a.metadata_source, a.metadata_fetched_at) == (True, None, None)


@pytest.mark.parametrize("answer", [_answer("0"), _answer(" 1 ", OTHER_BOOK)])
def test_a_clear_not_found_settles_a_pending_item(
    library_session, make_ndl_client, ndl_calls, answer
) -> None:
    library_session.add(_item("a", NONE))
    library_session.commit()
    before = library_session.get(LibraryItem, "a").received_at

    def handler(request: httpx.Request) -> httpx.Response:
        ndl_calls.append(request.url.params["isbn"])
        return httpx.Response(200, text=answer)

    for _ in range(2):  # the second run has nothing left to ask
        assert asyncio.run(retry_pending(library_session, make_ndl_client(handler))) == 0
    assert ndl_calls == [NONE]
    a = library_session.get(LibraryItem, "a", populate_existing=True)
    assert (a.metadata_pending, a.metadata_source, a.lookup_metadata) == (False, "ndl", None)
    assert a.metadata_fetched_at is not None
    assert a.received_at > before  # devices with an offline copy hear of it
    assert (a.title, a.updated_at) == ("My Title", datetime(2026, 1, 1, tzinfo=UTC))


def test_a_not_found_for_the_old_isbn_does_not_settle_the_new_one(
    library_session, make_ndl_client, ndl_xml
) -> None:
    item_id = str(uuid.uuid4())
    library_session.add(_item(item_id, NONE))
    library_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        _put_via_other_session(item_id, SHANGRILA, 5)
        return httpx.Response(200, text=ndl_xml(NONE))

    assert asyncio.run(retry_pending(library_session, make_ndl_client(handler))) == 0
    row = library_session.get(LibraryItem, item_id, populate_existing=True)
    assert (row.isbn13, row.metadata_pending, row.metadata_source) == (SHANGRILA, True, None)
    assert asyncio.run(retry_pending(library_session, make_ndl_client())) == 1


def test_a_late_not_found_does_not_wipe_details_found_meanwhile(
    library_session, make_ndl_client, ndl_xml
) -> None:
    library_session.add(_item("a", NONE))
    library_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        db = sqlite3.connect(get_settings().data_dir / "lifeboard.db", isolation_level=None)
        db.execute(
            "UPDATE library_items SET metadata_pending = 0, metadata = ? WHERE id = 'a'",
            ('{"title": "Found"}',),
        )
        db.close()
        return httpx.Response(200, text=ndl_xml(NONE))

    assert asyncio.run(retry_pending(library_session, make_ndl_client(handler))) == 0
    a = library_session.get(LibraryItem, "a", populate_existing=True)
    assert a.lookup_metadata == {"title": "Found"}


def _item(item_id: str, isbn: str | None, **kw) -> LibraryItem:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return LibraryItem(
        id=item_id,
        status="owned",
        isbn13=isbn,
        title="My Title",
        metadata_pending=isbn is not None,
        created_at=now,
        updated_at=now,
        received_at=now,
        **kw,
    )


def test_retry_pending_fills_metadata_only(library_session, make_ndl_client) -> None:
    library_session.add(_item("a", SHANGRILA))
    library_session.add(_item("b", NONE))
    library_session.add(_item("c", None))
    library_session.add(_item("d", VOL22, deleted_at=datetime(2026, 2, 1, tzinfo=UTC)))
    library_session.commit()

    resolved = asyncio.run(retry_pending(library_session, make_ndl_client()))
    assert resolved == 1

    a = library_session.get(LibraryItem, "a")
    assert a is not None
    assert a.metadata_pending is False
    assert a.metadata_source == "ndl"
    assert a.metadata_fetched_at is not None
    assert a.lookup_metadata is not None
    assert a.lookup_metadata["title"] == "シャングリラフロンティア"
    assert a.title == "My Title"
    assert a.updated_at == datetime(2026, 1, 1, tzinfo=UTC)
    pending = {i.id: i.metadata_pending for i in library_session.exec(select(LibraryItem))}
    assert pending == {"a": False, "b": False, "c": False, "d": True}  # NDL has no b; d is deleted


def _put_via_other_session(
    item_id: str, isbn: str, minutes: int, title: str = "My Title", **kw
) -> None:
    from datetime import timedelta

    from sqlmodel import Session

    from lifeboard.core.db import get_engine
    from lifeboard.plugins.library.models import LibraryItemIn
    from lifeboard.plugins.library.routes import put_item

    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    body = LibraryItemIn(
        status="owned",
        title=title,
        isbn13=isbn,
        created_at=t0,
        updated_at=t0 + timedelta(minutes=minutes),
        **kw,
    )
    with Session(get_engine()) as other:
        put_item(uuid.UUID(item_id), body, other)


def test_retry_pending_skips_item_whose_isbn_changed_during_fetch(
    library_session, make_ndl_client, ndl_xml
) -> None:
    item_id = str(uuid.uuid4())
    library_session.add(_item(item_id, VOL22))
    library_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        isbn = request.url.params["isbn"]
        if isbn == VOL22:
            _put_via_other_session(item_id, NONE, 5)
        return httpx.Response(200, text=ndl_xml(isbn))

    resolved = asyncio.run(retry_pending(library_session, make_ndl_client(handler)))
    assert resolved == 0
    row = library_session.get(LibraryItem, item_id, populate_existing=True)
    assert row is not None
    assert row.isbn13 == NONE
    assert row.metadata_pending is True
    assert row.lookup_metadata is None


def test_retry_pending_holds_no_write_lock_while_fetching(
    library_session, make_ndl_client, ndl_xml
) -> None:
    ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    library_session.add(_item(ids[0], VOL22))
    library_session.add(_item(ids[1], SHANGRILA))
    library_session.commit()
    outcomes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if len(outcomes) < 2:
            conn = sqlite3.connect(get_settings().data_dir / "lifeboard.db", timeout=0.2)
            try:
                conn.execute("UPDATE library_items SET notes = 'x'")
                conn.commit()
                outcomes.append("ok")
            except sqlite3.OperationalError as e:
                outcomes.append(str(e))
            finally:
                conn.close()
        return httpx.Response(200, text=ndl_xml(request.url.params["isbn"]))

    assert asyncio.run(retry_pending(library_session, make_ndl_client(handler))) == 2
    assert outcomes == ["ok", "ok"]


def test_retry_pending_goes_on_after_a_miss_and_indexes_what_it_finds(
    library_session, make_ndl_client, ndl_calls
) -> None:
    library_session.add(_item("a", NONE))
    library_session.add(_item("b", SHANGRILA))
    library_session.commit()
    assert search_item_ids(library_session, "クソゲーハンター") == []
    assert asyncio.run(retry_pending(library_session, make_ndl_client())) == 1
    assert ndl_calls == [NONE, SHANGRILA]
    assert search_item_ids(library_session, "クソゲーハンター") == ["b"]


def test_retry_pending_skips_a_deleted_item(library_session, make_ndl_client, ndl_calls) -> None:
    library_session.add(_item("a", SHANGRILA, deleted_at=datetime(2026, 2, 1, tzinfo=UTC)))
    library_session.commit()
    assert asyncio.run(retry_pending(library_session, make_ndl_client())) == 0
    assert ndl_calls == []


def test_retry_pending_keeps_an_edit_made_during_the_fetch(
    library_session, make_ndl_client, ndl_xml
) -> None:
    item_id = str(uuid.uuid4())
    library_session.add(_item(item_id, SHANGRILA))
    library_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        _put_via_other_session(item_id, SHANGRILA, 5, title="Edited meanwhile")
        return httpx.Response(200, text=ndl_xml(SHANGRILA))

    assert asyncio.run(retry_pending(library_session, make_ndl_client(handler))) == 1
    row = library_session.get(LibraryItem, item_id, populate_existing=True)
    assert (row.title, row.updated_at) == (
        "Edited meanwhile",
        datetime(2026, 1, 1, 0, 5, tzinfo=UTC),
    )
    assert (row.metadata_pending, row.metadata_source) == (False, "ndl")
    assert search_item_ids(library_session, "Edited meanwhile") == [item_id]


def test_retry_pending_skips_an_item_deleted_during_the_fetch(
    library_session, make_ndl_client, ndl_xml
) -> None:
    item_id = str(uuid.uuid4())
    library_session.add(_item(item_id, SHANGRILA))
    library_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        deleted_at = datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
        _put_via_other_session(item_id, SHANGRILA, 5, deleted_at=deleted_at)
        return httpx.Response(200, text=ndl_xml(SHANGRILA))

    assert asyncio.run(retry_pending(library_session, make_ndl_client(handler))) == 0
    assert search_item_ids(library_session, "クソゲーハンター") == []


def test_retry_pending_logs_an_unexpected_error_and_goes_on(
    library_session, make_ndl_client, ndl_xml, caplog
) -> None:
    library_session.add(_item("a", VOL22))
    library_session.add(_item("b", SHANGRILA))
    library_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["isbn"] == VOL22:
            raise RuntimeError("boom")
        return httpx.Response(200, text=ndl_xml(SHANGRILA))

    assert asyncio.run(retry_pending(library_session, make_ndl_client(handler))) == 1
    (record,) = [r for r in caplog.records if r.levelname == "ERROR"]
    assert record.getMessage() == "library retry of item a failed"
    assert record.exc_info is not None
    a = library_session.get(LibraryItem, "a")
    assert a is not None and a.metadata_pending is True


def test_http_client_has_a_finite_timeout() -> None:
    timeout = new_http_client().timeout
    limits = [timeout.connect, timeout.read, timeout.write, timeout.pool]
    assert all(limit is not None and 0 < limit <= 30 for limit in limits), limits
