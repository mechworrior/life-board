"""Two writers on the same row: the newer one wins whole, whoever gets in first."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.plugins.library.fts import search_item_ids
from lifeboard.plugins.library.models import (
    LibraryCollection,
    LibraryCollectionIn,
    LibraryItem,
    LibraryItemIn,
    LibraryLookupCache,
)
from lifeboard.plugins.library.ndl import lookup, retry_pending
from lifeboard.plugins.library.routes import put_collection, put_item
from tests.library.conftest import rival_after_read

SHANGRILA = "9784065411100"
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
KEY = uuid.UUID("11111111-2222-4333-8444-555555555555")


def _item(minutes: int, **kw) -> LibraryItemIn:
    return LibraryItemIn.model_validate(
        {
            "status": "owned",
            "created_at": T0,
            "updated_at": T0 + timedelta(minutes=minutes),
            **kw,
        }
    )


def _collection(minutes: int, **kw) -> LibraryCollectionIn:
    return LibraryCollectionIn.model_validate(
        {"created_at": T0, "updated_at": T0 + timedelta(minutes=minutes), **kw}
    )


def _stored(model, key=KEY):
    with Session(get_engine()) as session:
        return session.get(model, str(key))


@pytest.mark.parametrize("exists", [True, False], ids=["update", "first-put"])
@pytest.mark.parametrize(("mine", "theirs"), [(5, 10), (10, 5)], ids=["older", "newer"])
def test_item_put_race_newer_wins_whole(library_session, exists, mine, theirs) -> None:
    if exists:
        put_item(KEY, _item(0, title="Base", notes="base"), library_session)
    # The two writes change different fields, so a lost update shows up as a mix.
    bodies = {
        mine: _item(mine, title="Base", notes="mine", collection_ids=["m"]),
        theirs: _item(theirs, title="Theirs", notes="base", collection_ids=["t"]),
    }
    with rival_after_read("library_items", lambda s: put_item(KEY, bodies[theirs], s)):
        put_item(KEY, bodies[mine], library_session)
    newest = bodies[max(mine, theirs)]
    row = _stored(LibraryItem)
    assert (row.title, row.notes, row.collection_ids, row.updated_at) == (
        newest.title,
        newest.notes,
        newest.collection_ids,
        newest.updated_at,
    )
    assert search_item_ids(library_session, "theirs") == ([str(KEY)] if theirs > mine else [])


@pytest.mark.parametrize("exists", [True, False], ids=["update", "first-put"])
@pytest.mark.parametrize(("mine", "theirs"), [(5, 10), (10, 5)], ids=["older", "newer"])
def test_collection_put_race_newer_wins_whole(library_session, exists, mine, theirs) -> None:
    if exists:
        put_collection(KEY, _collection(0, name="Base"), library_session)
    bodies = {
        mine: _collection(mine, name="Base", description="mine"),
        theirs: _collection(theirs, name="Theirs", sort_order=3),
    }
    with rival_after_read("library_collections", lambda s: put_collection(KEY, bodies[theirs], s)):
        put_collection(KEY, bodies[mine], library_session)
    newest = bodies[max(mine, theirs)]
    row = _stored(LibraryCollection)
    assert (row.name, row.description, row.sort_order, row.updated_at) == (
        newest.name,
        newest.description,
        newest.sort_order,
        newest.updated_at,
    )


@pytest.mark.parametrize(
    "put",
    [
        lambda minutes, s: put_item(KEY, _item(minutes), s),
        lambda minutes, s: put_collection(KEY, _collection(minutes, name="x"), s),
    ],
    ids=["item", "collection"],
)
def test_losing_put_releases_the_write_lock(library_session, put) -> None:
    put(10, library_session)
    put(5, library_session)
    # library_session is still open, as it is until a response has been sent.
    raw = get_engine().raw_connection()
    try:
        raw.execute("PRAGMA busy_timeout=0")
        raw.execute("BEGIN IMMEDIATE")
        raw.rollback()
    finally:
        raw.close()


def test_retry_never_fills_an_item_whose_isbn_was_just_cleared(
    library_session, make_ndl_client
) -> None:
    put_item(KEY, _item(0, title="Mine", isbn13=SHANGRILA), library_session)
    cleared = _item(5, title="Edited", isbn13=None)
    # SELECT 1 lists the pending items, SELECT 2 is the re-read after the fetch.
    with rival_after_read("library_items", lambda s: put_item(KEY, cleared, s), nth=2):
        asyncio.run(retry_pending(library_session, make_ndl_client()))
    row = _stored(LibraryItem)
    assert (row.title, row.isbn13, row.metadata_pending) == ("Edited", None, False)
    assert (row.lookup_metadata, row.metadata_source) == (None, None)
    assert search_item_ids(library_session, "edited") == [str(KEY)]
    assert search_item_ids(library_session, "シャングリラ") == []


def test_concurrent_first_lookups_of_one_isbn_both_answer(library_session, make_ndl_client) -> None:
    def rival(session: Session) -> None:
        session.merge(
            LibraryLookupCache(
                isbn13=SHANGRILA, source="ndl", status="not_found", raw="<rss/>", fetched_at=T0
            )
        )
        session.commit()

    # SELECT 1 checks the cache, SELECT 2 is the read before the write.
    with rival_after_read("library_lookup_cache", rival, nth=2):
        result = asyncio.run(lookup(library_session, make_ndl_client(), SHANGRILA))
    assert result.status == "found"
