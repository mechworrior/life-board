from datetime import UTC, datetime

from lifeboard.plugins.library.fts import index_item, search_item_ids
from lifeboard.plugins.library.models import LibraryItem

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _item(item_id: str, **kw) -> LibraryItem:
    return LibraryItem(
        id=item_id, status="owned", created_at=NOW, updated_at=NOW, received_at=NOW, **kw
    )


def test_search_japanese(library_session) -> None:
    item = _item(
        "a",
        title="シャングリラ・フロンティア",
        subtitle="クソゲーハンター、神ゲーに挑まんとす",
        creators=[{"name": "硬梨菜", "yomi": "カタリナ", "role": "原作"}],
    )
    other = _item("b", title="ほぼ日手帳の秘密")
    for i in (item, other):
        library_session.add(i)
        index_item(library_session, i)
    library_session.commit()

    assert search_item_ids(library_session, "シャングリラフロンティア") == ["a"]
    assert search_item_ids(library_session, "フロンティア") == ["a"]
    assert search_item_ids(library_session, "硬梨") == ["a"]
    assert search_item_ids(library_session, "カタリナ") == ["a"]
    assert search_item_ids(library_session, "手帳") == ["b"]
    assert search_item_ids(library_session, "存在しない本") == []
    assert search_item_ids(library_session, "") == []
    assert search_item_ids(library_session, '"') == []


def test_reindex_replaces_row_and_deleted_has_none(library_session) -> None:
    item = _item("a", title="Old Title Here")
    library_session.add(item)
    index_item(library_session, item)
    item.title = "New Title Here"
    index_item(library_session, item)
    assert search_item_ids(library_session, "old title") == []
    assert search_item_ids(library_session, "new title") == ["a"]
    item.deleted_at = NOW
    index_item(library_session, item)
    assert search_item_ids(library_session, "new title") == []


def test_metadata_fallback_when_my_fields_empty(library_session) -> None:
    item = _item("a", lookup_metadata={"title": "メタデータ題名", "series": "メタ叢書"})
    library_session.add(item)
    index_item(library_session, item)
    assert search_item_ids(library_session, "題名") == ["a"]
    assert search_item_ids(library_session, "メタ叢書") == ["a"]


def test_short_query_escapes_like_wildcards(library_session) -> None:
    item = _item("a", title="abc")
    library_session.add(item)
    index_item(library_session, item)
    assert search_item_ids(library_session, "%") == []
    assert search_item_ids(library_session, "_") == []
