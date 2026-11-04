import asyncio
from datetime import UTC, datetime

from lifeboard.core.plugin import Ctx
from lifeboard.core.settings import get_settings
from lifeboard.plugins.library.matching import (
    CheckOwnedArgs,
    SeriesStatusArgs,
    check_owned,
    check_owned_tool,
    series_status,
    series_status_tool,
)
from lifeboard.plugins.library.models import LibraryItem, LibraryLookupCache

NOW = datetime(2026, 1, 1, tzinfo=UTC)
EXPANSION = "9784065411100"
REGULAR = "9784065390924"


def _item(item_id: str, status: str = "owned", **kw) -> LibraryItem:
    return LibraryItem(
        id=item_id, status=status, created_at=NOW, updated_at=NOW, received_at=NOW, **kw
    )


def _sf(item_id: str, volume: str | None, status: str = "owned", **kw) -> LibraryItem:
    return _item(
        item_id,
        status,
        title="シャングリラ・フロンティア",
        series="シャングリラ・フロンティア",
        series_index=volume,
        **kw,
    )


def test_isbn_match_prefers_owned_over_lent_and_wishlist() -> None:
    items = [
        _item("w", "wishlist", isbn13=EXPANSION),
        _item("l", "lent", isbn13=EXPANSION),
        _item("o", "owned", isbn13=EXPANSION),
    ]
    result = check_owned(items, isbn="978-4-06-541110-0")
    assert result.verdict == "owned"
    assert result.matches == ["o", "l", "w"]
    assert check_owned(items[:2], isbn=EXPANSION).verdict == "lent"
    assert check_owned(items[:1], isbn=EXPANSION).verdict == "wishlist"


def test_deleted_and_gone_are_ignored() -> None:
    items = [
        _item("d", isbn13=EXPANSION, deleted_at=NOW),
        _item("g", "gone", isbn13=EXPANSION),
    ]
    assert check_owned(items, isbn=EXPANSION).verdict == "not_found"


def test_different_edition_when_same_volume_other_isbn() -> None:
    regular_24 = _sf("r24", "24", isbn13="9784065390917")
    result = check_owned([regular_24], isbn=EXPANSION, series="シャングリラフロンティア", volume=24)
    assert result.verdict == "different_edition"
    assert result.matches == ["r24"]


def test_isbn_match_beats_different_edition() -> None:
    items = [_sf("r24", "24", isbn13="9784065390917"), _sf("x24", "24", isbn13=EXPANSION)]
    result = check_owned(items, isbn=EXPANSION, series="シャングリラ・フロンティア", volume=24)
    assert result.verdict == "owned"
    assert result.matches == ["x24"]


def test_series_and_volume_from_title() -> None:
    items = [_sf("v24", "24"), _sf("v25", "25", "wishlist")]
    for title in (
        "シャングリラ・フロンティア 24",
        "シャングリラフロンティア(24)",
        "シャングリラ・フロンティア24巻",
    ):
        result = check_owned(items, title=title)
        assert (result.verdict, result.matches) == ("owned", ["v24"])
    assert (
        check_owned(items, series="シャングリラ・フロンティア", volume="第25巻").verdict
        == "wishlist"
    )
    assert check_owned(items, title="シャングリラ・フロンティア 26").verdict == "not_found"


def test_series_falls_back_to_metadata() -> None:
    item = _item("m", lookup_metadata={"series": "シャングリラフロンティア", "series_index": "7"})
    assert check_owned([item], series="シャングリラ・フロンティア", volume=7).verdict == "owned"


def test_full_text_title_and_creator() -> None:
    items = [
        _item(
            "a",
            title="ほぼ日手帳の秘密",
            subtitle="14万人が使って",
            title_yomi="ホボニチ テチョウ ノ ヒミツ",
            creators=[{"name": "山田浩子", "yomi": "ヤマダ ヒロコ", "role": "編著"}],
        ),
        _item("b", "wishlist", title="別の本", creators=[{"name": "山田太郎"}]),
    ]
    assert check_owned(items, title="手帳の秘密").matches == ["a"]
    assert check_owned(items, title="14万人").matches == ["a"]
    assert check_owned(items, title="ほぼにち てちょう").verdict == "owned"
    assert check_owned(items, creator="山田, 浩子").matches == ["a"]
    assert check_owned(items, creator="やまだ ひろこ").matches == ["a"]
    assert check_owned(items, title="手帳", creator="山田太郎").verdict == "not_found"
    assert check_owned(items, creator="山田").matches == ["a", "b"]
    assert check_owned(items, title="存在しない").verdict == "not_found"
    assert check_owned(items).verdict == "not_found"


def test_series_status_gaps_and_other_volumes() -> None:
    items = [
        _sf("1", "1"),
        _sf("2", "2", "lent"),
        _sf("5", "5"),
        _sf("5b", "第5巻"),
        _sf("up", "上"),
        _sf("w", "9", "wishlist"),
        _sf("d", "12", deleted_at=NOW),
        _item("other", title="別シリーズ", series="別", series_index="30"),
    ]
    status = series_status(items, "シャングリラフロンティア")
    assert status.series == "シャングリラフロンティア"
    assert status.owned_volumes == [1, 2, 5]
    assert status.highest == 5
    assert status.gaps == [3, 4]
    assert status.other_volumes == ["上"]


def test_series_status_empty() -> None:
    status = series_status([], "なし")
    assert (status.owned_volumes, status.gaps, status.highest) == ([], [], None)


def _ctx(session) -> Ctx:
    return Ctx(session=session, settings=get_settings())


def test_tools_over_database(library_session, ndl_xml) -> None:
    library_session.add(_sf("v1", "1"))
    library_session.add(_sf("v24", "24", isbn13="9784065390917"))
    library_session.add(_sf("gone", "3", "gone"))
    library_session.add(
        LibraryLookupCache(
            isbn13=EXPANSION, source="ndl", status="found", raw=ndl_xml(EXPANSION), fetched_at=NOW
        )
    )
    library_session.commit()
    ctx = _ctx(library_session)

    # series and volume come from the cached lookup for the ISBN
    result = asyncio.run(check_owned_tool(ctx, CheckOwnedArgs(isbn=EXPANSION)))
    assert (result.verdict, result.matches) == ("different_edition", ["v24"])
    result = asyncio.run(
        check_owned_tool(ctx, CheckOwnedArgs(title="シャングリラ・フロンティア 1"))
    )
    assert result.verdict == "owned"

    status = asyncio.run(
        series_status_tool(ctx, SeriesStatusArgs(series="シャングリラ・フロンティア"))
    )
    assert status.owned_volumes == [1, 24]
    assert status.gaps == list(range(2, 24))


def test_series_status_ignores_non_volume_indexes() -> None:
    items = [
        _item("a", series="Almanac", series_index="2024年版"),
        _item("b", series="Almanac", series_index="99999999"),
        _item("c", series="Almanac", series_index="2"),
    ]
    status = series_status(items, "Almanac")
    assert status.owned_volumes == [2]
    assert status.gaps == [1]
    assert status.other_volumes == ["2024年版", "99999999"]


def test_title_normalizing_to_nothing_is_not_given() -> None:
    items = [_item("a", title="Dune")]
    assert check_owned(items, title="・").verdict == "not_found"
    assert check_owned(items, creator=" ・ ").verdict == "not_found"
    assert check_owned(items, title="・", creator="Dune").verdict == "not_found"


def test_title_with_embedded_number_is_not_split() -> None:
    items = [_item("a", title="Other", series="1Q", series_index="84")]
    assert check_owned(items, title="1Q84").verdict == "not_found"
    assert check_owned(items, title="1Q 84").verdict == "owned"
    assert check_owned(items, title="1Q第84巻").verdict == "owned"
    assert check_owned(items, title="1Q（84）").verdict == "owned"


def test_wishlist_copy_of_another_edition_is_wishlist() -> None:
    wish = _item("w", "wishlist", series="S", series_index="3")
    assert check_owned([wish], isbn=EXPANSION, series="S", volume=3).verdict == "wishlist"
    lent = _item("l", "lent", series="S", series_index="3")
    result = check_owned([wish, lent], isbn=EXPANSION, series="S", volume=3)
    assert result.verdict == "different_edition"
