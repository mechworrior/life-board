import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from lifeboard.core.plugin import Ctx, ToolInputError
from lifeboard.core.settings import get_settings
from lifeboard.plugins.library.matching import (
    CheckOwnedArgs,
    SeriesStatusArgs,
    check_owned,
    check_owned_for_session,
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
    for part in ("手帳の秘密", "14万人", "ほぼにち てちょう"):
        result = check_owned(items, title=part)
        assert (result.verdict, result.matches) == ("maybe", ["a"])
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


def _titan(volume: int | None, **kw) -> LibraryItem:
    return _item(
        f"t{volume}",
        title="進撃の巨人",
        title_yomi="シンゲキ ノ キョジン",
        series="進撃の巨人",
        series_index=None if volume is None else str(volume),
        **kw,
    )


TITANS = [_titan(1), _titan(3)]
JUJUTSU_10 = [_item("j10", title="呪術廻戦 10")]  # only a title, no series or index


@pytest.mark.parametrize(
    "title",
    [
        "進撃の巨人3",
        "進撃の巨人 3",
        "進撃の巨人 ３",
        "進撃の巨人 vol.3",
        "進撃の巨人 Vol. 3",
        "進撃の巨人 volume 3",
        "進撃の巨人vol3",
        "進撃の巨人 #3",
        "進撃の巨人（３）",
        "進撃の巨人 (第3巻)",
        "進撃の巨人 第3巻",
        "進撃の巨人3巻",
        "しんげきのきょじん 3",
        "しんげきのきょじん3",
        "シンゲキノキョジン 第3巻",
    ],
)
def test_title_with_a_volume_finds_that_volume(title) -> None:
    result = check_owned(TITANS, title=title)
    assert (result.verdict, result.matches) == ("owned", ["t3"])


@pytest.mark.parametrize(
    "asked",
    [
        {"title": "進撃の巨人", "volume": 9},
        {"title": "進撃の巨人", "volume": "9"},
        {"title": "進撃の巨人", "volume": "上"},
        {"title": "進撃の巨人", "volume": 1000},
        {"title": "進撃の巨人", "volume": 13},
        {"title": "進撃の巨人 3", "volume": 9},
        {"series": "進撃の巨人", "volume": 9},
        {"series": "進撃の巨人", "title": "進撃の巨人", "volume": 9},
        {"series": "別の漫画", "title": "進撃の巨人 3"},
        {"series": "別の漫画", "title": "進撃の巨人"},
        {"title": "進撃の巨人9"},
        {"title": "進撃の巨人 33"},
        {"title": "進撃の巨人33"},
        {"title": "進撃の巨人 #9"},
        {"title": "進撃の巨人 vol.9"},
        {"title": "進撃の巨人 3.5"},
        {"title": "進撃の巨人展 3"},
        {"title": "巨人 3"},
        {"title": "巨人3"},
        {"creator": "諫山創", "volume": 9},
        {"creator": "諫山創", "volume": 3},  # neither names a book
        {"volume": 3},
        {"isbn": EXPANSION, "volume": 3},
        {"isbn": EXPANSION, "creator": "諫山創", "volume": 3},
        {"isbn": EXPANSION, "series": "進撃の巨人"},  # which volume is not known
        {"title": "進撃の巨人 3", "creator": "別の人"},
    ],
)
def test_a_given_volume_series_or_creator_is_never_ignored(asked) -> None:
    items = [_titan(v, creators=[{"name": "諫山創"}]) for v in (1, 3)]
    assert check_owned(items, **asked).verdict == "not_found"


@pytest.mark.parametrize(
    "asked",
    [
        {"title": "進撃の巨人", "volume": 3},
        {"title": "進撃の巨人", "volume": "第3巻"},
        {"title": "進撃の巨人", "volume": "vol.3"},
        {"title": "進撃の巨人", "volume": "#3"},
        {"title": "進撃の巨人 3", "volume": 3},
        {"series": "しんげきのきょじん", "volume": 3},
        {"series": "進撃の巨人", "title": "進撃の巨人", "volume": 3},
        {"series": "進撃の巨人", "title": "進撃の巨人 3"},
        {"series": "進撃の巨人", "title": "第3巻"},
        {"title": "進撃の巨人 3", "creator": "諫山創"},
    ],
)
def test_volume_given_apart_from_the_title(asked) -> None:
    items = [_titan(v, creators=[{"name": "諫山創"}]) for v in (1, 3)]
    result = check_owned(items, **asked)
    assert (result.verdict, result.matches) == ("owned", ["t3"])


@pytest.mark.parametrize(
    "asked",
    [
        {"series": "進撃の巨人"},
        {"series": "しんげきのきょじん"},
    ],
)
def test_series_only_answers_for_the_series(asked) -> None:
    result = check_owned(TITANS, **asked)
    assert (result.verdict, result.matches) == ("owned", ["t1", "t3"])
    assert check_owned([_item("x", title="別の本")], **asked).verdict == "not_found"


@pytest.mark.parametrize(
    "asked",
    [
        {"title": "進撃の巨人"},
        {"title": "しんげきのきょじん"},
        {"title": "進撃の巨人", "volume": " "},
        {"title": "進撃の巨人", "series": "進撃の巨人"},
    ],
)
def test_a_title_that_names_a_series_is_a_maybe(asked) -> None:
    result = check_owned(TITANS, **asked)
    assert (result.verdict, result.matches) == ("maybe", ["t1", "t3"])
    assert check_owned([_item("x", title="別の本")], **asked).verdict == "not_found"


def test_series_only_finds_an_item_that_only_has_a_title() -> None:
    assert check_owned(JUJUTSU_10, series="呪術廻戦").matches == ["j10"]
    assert check_owned(JUJUTSU_10, series="呪術").verdict == "not_found"


@pytest.mark.parametrize(
    ("asked", "verdict"),
    [
        ({"title": "呪術廻戦 10"}, "owned"),
        ({"title": "呪術廻戦10"}, "owned"),
        ({"title": "呪術廻戦 第10巻"}, "owned"),
        ({"title": "呪術廻戦（10）"}, "owned"),
        ({"title": "呪術廻戦", "volume": 10}, "owned"),
        ({"series": "呪術廻戦", "volume": 10}, "owned"),
        ({"title": "呪術廻戦 1"}, "not_found"),
        ({"title": "呪術廻戦1"}, "not_found"),
        ({"title": "呪術廻戦 0"}, "not_found"),
        ({"title": "呪術廻戦 100"}, "not_found"),
        ({"title": "呪術廻戦", "volume": 1}, "not_found"),
        ({"title": "呪術廻戦", "volume": 0}, "not_found"),
    ],
)
def test_volume_held_only_in_the_item_title(asked, verdict) -> None:
    assert check_owned(JUJUTSU_10, **asked).verdict == verdict


@pytest.mark.parametrize(
    ("held", "asked", "verdict"),
    [
        ("呪術廻戦 10 特装版", "呪術廻戦 10", "owned"),
        ("呪術廻戦10", "呪術廻戦 10", "owned"),
        ("呪術廻戦 第10巻", "呪術廻戦 10", "owned"),
        ("劇場版 呪術廻戦 10", "呪術廻戦 10", "not_found"),
        ("新進撃の巨人 3", "進撃の巨人3", "not_found"),
        ("ジョジョ 第3部", "ジョジョ 3", "not_found"),
        ("ジョジョ 2010年版", "ジョジョ 20", "not_found"),
        ("X2 3", "X23", "not_found"),
        ("X23", "X2 3", "not_found"),
        ("C# 3", "C# 3", "owned"),
        ("1984", "1984", "owned"),
        ("2001年宇宙の旅", "2001", "maybe"),
        ("2001年宇宙の旅", "200", "not_found"),
        ("14万人の本", "4万人", "not_found"),
        ("ゴルゴ13", "ゴルゴ13", "owned"),
        ("1Q84 BOOK1", "1Q84", "maybe"),
        ("1Q84 BOOK 1", "1Q84 BOOK 2", "not_found"),
        ("謎解き1Q84", "1Q84", "not_found"),
        ("Revol 3", "Revol 3", "owned"),
        ("Re 3", "Revol 3", "not_found"),
    ],
)
def test_digit_runs_match_whole(held, asked, verdict) -> None:
    assert check_owned([_item("a", title=held)], title=asked).verdict == verdict


def test_series_name_ending_in_a_number_is_not_a_volume() -> None:
    items = [_item("g5", title="俺の列伝", series="ゴルゴ13", series_index="5")]
    assert check_owned(items, title="ゴルゴ13").verdict == "maybe"
    assert check_owned(items, title="ゴルゴ13 5").verdict == "owned"
    assert check_owned(items, title="ゴルゴ13 6").verdict == "not_found"
    assert check_owned(items, title="ゴルゴ13", volume=6).verdict == "not_found"


def test_title_with_an_empty_reading_matches_nothing() -> None:
    assert check_owned(TITANS, title="、").verdict == "not_found"


def test_long_titles_are_matched_in_linear_time() -> None:
    started = time.monotonic()
    for title in (
        "a" + " " * 200_000 + "b",
        "1 " * 100_000 + "x",
        "(" * 200_000,
        "(あ" + "文庫" * 100_000,
        "特装版" * 70_000,
        " 上" * 100_000 + "x",
    ):
        assert check_owned(TITANS, title=title).verdict == "not_found"
    assert time.monotonic() - started < 10


def test_tool_refuses_an_invalid_isbn(library_session) -> None:
    for isbn in ("978-4-06-541110-1", "123"):
        args = CheckOwnedArgs(isbn=isbn, title="進撃の巨人")
        with pytest.raises(ToolInputError, match="invalid ISBN"):
            asyncio.run(check_owned_tool(_ctx(library_session), args))
    with pytest.raises(ToolInputError, match="give an isbn"):  # a blank ISBN is no ISBN
        asyncio.run(check_owned_tool(_ctx(library_session), CheckOwnedArgs(isbn=" ")))


def test_an_unknown_isbn_is_not_owned_through_another_book_by_the_same_creator() -> None:
    items = [_item("a", title="手帳", isbn13=REGULAR, creators=[{"name": "山田浩子"}])]
    assert check_owned(items, isbn=EXPANSION, creator="山田浩子").verdict == "not_found"
    assert check_owned(items, isbn=REGULAR, creator="山田浩子").verdict == "owned"
    assert check_owned(items, creator="山田浩子").verdict == "owned"


def _held(name: str, index: str | None = None, **kw) -> list[LibraryItem]:
    return [_item("h", title=name, series=name if index else None, series_index=index, **kw)]


@pytest.mark.parametrize(
    ("items", "title", "verdict"),
    [
        (_held("ノルウェイの森", "上"), "ノルウェイの森 上", "owned"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森(上)", "owned"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森（上）", "owned"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 上巻", "owned"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森上巻", "owned"),
        (_held("ノルウェイの森", "上巻"), "ノルウェイの森 上", "owned"),
        (_held("ノルウェイの森", "(上)"), "ノルウェイの森 上", "owned"),
        (_held("ノルウェイの森", "中"), "ノルウェイの森 中", "owned"),
        (_held("ノルウェイの森 上"), "ノルウェイの森(上)", "owned"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 下", "not_found"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森(下)", "not_found"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 下巻", "not_found"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 中", "not_found"),
        (_held("ノルウェイの森", "上"), "森 上", "not_found"),
        (_held("ノルウェイの森 上"), "ノルウェイの森 下", "not_found"),
        (_held("海", "上"), "海上", "not_found"),
        (_held("1Q84", "BOOK1"), "1Q84 BOOK 1", "owned"),
        (_held("1Q84", "BOOK1"), "1Q84 BOOK1", "owned"),
        (_held("1Q84", "BOOK 1"), "1Q84 BOOK1", "owned"),
        (_held("1Q84", "BOOK1"), "1Q84 BOOK 2", "not_found"),
        (_held("1Q84", "BOOK1"), "1Q84 BOOK 11", "not_found"),
        (_held("1Q84", "BOOK1"), "1Q84 1", "not_found"),
        (_held("The Jungle Book", "2"), "The Jungle Book 2", "owned"),
        (_held("The Jungle Book", "2"), "The Jungle Book 1", "not_found"),
    ],
)
def test_volumes_that_are_not_numbers(items, title, verdict) -> None:
    assert check_owned(items, title=title).verdict == verdict


def test_word_volume_given_apart_from_the_title() -> None:
    items = _held("ノルウェイの森 上")
    assert check_owned(items, series="ノルウェイの森", volume="上巻").verdict == "owned"
    assert check_owned(items, series="ノルウェイの森", volume="下").verdict == "not_found"


@pytest.mark.parametrize(
    "template",
    [
        "進撃の巨人({}) (講談社コミックス)",
        "進撃の巨人 {} 特装版",
        "進撃の巨人（{}）【特装版】",
        "進撃の巨人 {}巻 初回限定版 (講談社コミックス)",
        "進撃の巨人 {} [通常版]",
        "進撃の巨人 {} (ジャンプコミックスDIGITAL)",
    ],
)
def test_edition_notes_after_a_volume_are_not_part_of_the_title(template) -> None:
    result = check_owned(TITANS, title=template.format(3))
    assert (result.verdict, result.matches) == ("owned", ["t3"])
    for unowned in (4, 33, "四", "上"):
        assert check_owned(TITANS, title=template.format(unowned)).verdict == "not_found"


@pytest.mark.parametrize(
    ("items", "title", "verdict"),
    [
        (_held("容疑者Xの献身"), "容疑者Xの献身 (文春文庫)", "owned"),
        (_held("容疑者Xの献身"), "容疑者Xの献身（中公文庫）", "owned"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 (上) (講談社文庫)", "owned"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 (下) (講談社文庫)", "not_found"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 (下 講談社文庫)", "not_found"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 (下巻 講談社文庫)", "not_found"),
        (_held("ノルウェイの森", "上"), "ノルウェイの森 (後編)", "not_found"),
        (_held("進撃の巨人", "3"), "進撃の巨人 (外伝)", "not_found"),
        (_held("進撃の巨人", "3"), "進撃の巨人 (ジャンプコミックス 4)", "not_found"),
        (_held("進撃の巨人", "3"), "進撃の巨人 (4 ジャンプコミックス)", "not_found"),
        # These renumber the volumes: their 3 is another book.
        (_held("進撃の巨人", "3"), "進撃の巨人 3 完全版", "not_found"),
        (_held("進撃の巨人", "3"), "進撃の巨人 3 (講談社漫画文庫)", "not_found"),
        (_held("別の本"), "(文春文庫)", "not_found"),
    ],
)
def test_only_known_labels_are_dropped_from_a_title(items, title, verdict) -> None:
    assert check_owned(items, title=title).verdict == verdict


def test_number_glued_to_an_unknown_name_is_part_of_the_title() -> None:
    assert check_owned(_held("ゴルゴ13外伝"), title="ゴルゴ13").verdict == "maybe"


def test_whole_title_can_be_a_series_name_that_ends_in_a_number() -> None:
    items = [_item("a", title="撃墜", series="エリア88", series_index="5")]
    assert check_owned(items, title="エリア 88").verdict == "maybe"


def test_the_exact_title_is_looked_for_in_the_series_and_by_the_creator_asked_for() -> None:
    items = [
        _item("a", title="短編集", series="春", creators=[{"name": "山田"}]),
        _item("b", title="短編集 補遺", series="夏", creators=[{"name": "佐藤"}]),
    ]
    assert check_owned(items, title="短編集").matches == ["a"]
    for more in ({"series": "夏"}, {"creator": "佐藤"}):
        result = check_owned(items, title="短編集", **more)
        assert (result.verdict, result.matches) == ("maybe", ["b"])


def _record_xml(title: str, creator: str | None = None) -> str:
    return (
        '<rss xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcndl="http://ndl.go.jp/dcndl/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><channel><item>'
        f"<dc:title>{title}</dc:title>"
        + (f"<dc:creator>{creator}</dc:creator>" if creator else "")
        + f'<dc:identifier xsi:type="dcndl:ISBN">{EXPANSION}</dc:identifier>'
        "</item></channel></rss>"
    )


@pytest.mark.parametrize(
    ("held", "record", "verdict"),
    [
        ({"title": "容疑者Xの献身"}, ("容疑者Xの献身",), "different_edition"),
        ({"lookup_metadata": {"title": "容疑者Xの献身"}}, ("容疑者Xの献身",), "different_edition"),
        ({"title": "容疑者Xの献身", "status": "lent"}, ("容疑者Xの献身",), "different_edition"),
        ({"title": "容疑者Xの献身", "status": "wishlist"}, ("容疑者Xの献身",), "wishlist"),
        ({"title": "容疑者Xの献身", "status": "gone"}, ("容疑者Xの献身",), "not_found"),
        ({"title": "容疑者Xの献身 解説"}, ("容疑者Xの献身",), "not_found"),
        ({"title": "容疑者X"}, ("容疑者Xの献身",), "not_found"),
        ({"title": "短編集", "author": "東野圭吾"}, ("短編集", "東野, 圭吾"), "different_edition"),
        ({"title": "短編集", "author": "東野圭吾"}, ("短編集", "別の人"), "not_found"),
        ({"title": "短編集", "author": "東野圭吾"}, ("短編集",), "different_edition"),
        ({"title": "短編集"}, ("短編集", "東野, 圭吾"), "different_edition"),
        ({"title": "短編集", "subtitle": "春"}, ("短編集 : 春",), "different_edition"),
        ({"title": "短編集", "subtitle": "春"}, ("短編集 : 秋",), "not_found"),
        # A book named like a series is not one of its volumes.
        (
            {"title": "進撃の巨人", "series": "進撃の巨人", "series_index": "3"},
            ("進撃の巨人",),
            "not_found",
        ),
        ({"title": "進撃の巨人 3"}, ("進撃の巨人",), "not_found"),
    ],
)
def test_another_edition_of_a_book_without_a_volume(library_session, held, record, verdict) -> None:
    held = dict(held)
    author = held.pop("author", None)
    creators = [{"name": author}] if author else []
    library_session.add(_item("h", **held, creators=creators, isbn13=REGULAR))
    library_session.add(
        LibraryLookupCache(
            isbn13=EXPANSION,
            source="ndl",
            status="found",
            raw=_record_xml(*record),
            fetched_at=NOW,
        )
    )
    library_session.commit()
    result = check_owned_for_session(library_session, isbn=EXPANSION)
    assert (result.verdict, result.matches) == (verdict, [] if verdict == "not_found" else ["h"])


def test_a_maybe_by_title_gives_way_to_what_the_isbn_says(library_session, ndl_xml) -> None:
    def ask(isbn: str, title: str) -> tuple:
        result = check_owned_for_session(library_session, isbn=isbn, title=title)
        return result.verdict, result.matches

    library_session.add(_item("book", title="容疑者Xの献身", isbn13=REGULAR))
    library_session.add(_item("guide", title="容疑者Xの献身 解説"))
    library_session.add(
        LibraryLookupCache(
            isbn13=EXPANSION,
            source="ndl",
            status="found",
            raw=_record_xml("容疑者Xの献身"),
            fetched_at=NOW,
        )
    )
    library_session.commit()
    assert ask(EXPANSION, "容疑者X") == ("different_edition", ["book"])
    assert ask(REGULAR, "容疑者X") == ("owned", ["book"])
    assert ask("9784101010014", "容疑者X") == ("maybe", ["book", "guide"])


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({}, "give an isbn, title, creator or series"),
        ({"isbn": " ", "title": "", "creator": None}, "give an isbn, title, creator or series"),
        ({"title": "・"}, "give an isbn, title, creator or series"),
        ({"creator": " ・ "}, "give an isbn, title, creator or series"),
        ({"series": "・", "volume": 1}, "give an isbn, title, creator or series"),
        ({"volume": 1}, "give an isbn, title, creator or series"),
        ({"creator": "諫山創", "volume": 1}, "a volume needs a title, series or isbn"),
        ({"isbn": "123", "title": "x"}, "invalid ISBN"),
    ],
)
def test_check_owned_tool_refuses_an_empty_question(library_session, args, message) -> None:
    with pytest.raises(ToolInputError, match=message):
        asyncio.run(check_owned_tool(_ctx(library_session), CheckOwnedArgs(**args)))


def test_series_status_counts_volumes_known_only_by_title() -> None:
    items = [
        _item("y1", title="よつばと! 1"),
        _item("y2", "lent", title="よつばと! (2)"),
        _item("y3", title="よつばと!", series="よつばと!", series_index="3"),
        _item("y5", title="5巻", series="よつばと!", series_index="vol.5"),
        _item("w4", "wishlist", title="よつばと! 4"),
        _item("other", title="別の本 4", series="別の本", series_index="4"),
    ]
    status = series_status(items, "よつばと!")
    assert (status.owned_volumes, status.gaps, status.highest) == ([1, 2, 3, 5], [4], 5)
    assert status.other_volumes == []
    for volume in range(1, 7):
        held = check_owned(items, series="よつばと!", volume=volume).verdict in ("owned", "lent")
        assert held == (volume in (1, 2, 3, 5))


def test_series_status_tells_an_unknown_series_from_one_without_gaps(library_session) -> None:
    for item in (
        _titan(1),
        _item("g", "gone", title="売った本 1", series="売った本", series_index="1"),
        _item("w", "wishlist", title="欲しい本 2", series="欲しい本", series_index="2"),
    ):
        library_session.add(item)
    library_session.commit()

    def ask(series: str) -> tuple:
        args = SeriesStatusArgs(series=series)
        status = asyncio.run(series_status_tool(_ctx(library_session), args))
        return status.owned_volumes, status.gaps

    assert ask("進撃の巨人") == ([1], [])
    assert ask("しんげきのきょじん") == ([1], [])
    assert ask("欲しい本") == ([], [])  # wanted, none held
    for unknown in ("巨人", "売った本", "なし"):
        with pytest.raises(ToolInputError, match="full name"):
            ask(unknown)


@pytest.mark.parametrize("series", ["", " ", "・"])
def test_series_status_tool_refuses_a_blank_series(library_session, series) -> None:
    with pytest.raises(ToolInputError, match="give a series"):
        asyncio.run(series_status_tool(_ctx(library_session), SeriesStatusArgs(series=series)))


@pytest.mark.parametrize("model", [CheckOwnedArgs, SeriesStatusArgs])
def test_tool_args_refuse_unknown_fields(model) -> None:
    with pytest.raises(ValidationError):
        model(series="x", isbnn="9784065390917")


@pytest.mark.parametrize(("volume", "verdict"), [(24, "owned"), (25, "not_found"), (None, "owned")])
def test_check_owned_tool_answers_for_a_series(library_session, volume, verdict) -> None:
    library_session.add(_sf("v24", "24"))
    library_session.commit()
    args = CheckOwnedArgs(series="シャングリラフロンティア", volume=volume)
    assert asyncio.run(check_owned_tool(_ctx(library_session), args)).verdict == verdict


# Shared with web/plugins/library/src/matching.test.ts, the matcher the phone uses offline.
OFFLINE = Path(__file__).parent / "fixtures" / "check_owned.json"


@pytest.mark.parametrize(
    "group", json.loads(OFFLINE.read_text(encoding="utf-8")), ids=lambda g: g["name"]
)
def test_the_answers_shared_with_the_offline_matcher(group) -> None:
    items = []
    for fields in group["items"]:
        row = {"status": "owned"} | fields
        row["lookup_metadata"] = row.pop("metadata", None)
        row["deleted_at"] = NOW if row.pop("deleted", False) else None
        items.append(_item(row.pop("id"), **row))
    for asked in group["asks"]:
        question = {k: v for k, v in asked.items() if k not in ("verdict", "matches")}
        result = check_owned(items, **question)
        assert (result.verdict, result.matches) == (asked["verdict"], asked["matches"]), asked
