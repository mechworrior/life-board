import pytest

from lifeboard.plugins.library.normalize import (
    normalize_isbn,
    normalize_jan,
    normalize_name,
    normalize_text,
    normalize_yomi,
    parse_volume,
)


def test_normalize_text_drops_middle_dots_and_spaces() -> None:
    assert normalize_text("シャングリラ・フロンティア") == normalize_text(
        "シャングリラフロンティア"
    )
    assert normalize_text("ｼｬﾝｸﾞﾘﾗ･ﾌﾛﾝﾃｨｱ") == normalize_text("シャングリラフロンティア")
    assert normalize_text("ＫＣ ｍａｇａｚｉｎｅ") == "kcmagazine"


def test_normalize_name_ignores_separators() -> None:
    assert normalize_name("不二, 涼介") == normalize_name("不二/涼介") == normalize_name("不二涼介")


def test_normalize_yomi_folds_hiragana() -> None:
    assert (
        normalize_yomi("ふじ りょうすけ") == normalize_yomi("フジ, リョウスケ") == "フジリョウスケ"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("978-4-06-541110-0", "9784065411100"),
        ("9784065411100", "9784065411100"),
        ("4-434-06022-8", "9784434060229"),
        ("０-０００-０００００-０", "9780000000002"),
        ("0-000-00000-0", "9780000000002"),
        ("978-4-06-541110-1", None),
        ("4-434-06022-9", None),
        ("12345", None),
        ("", None),
        ("abcdefghij", None),
        ("\U00010a40" * 13, None),  # isdigit() but not int()
        ("\U00010a40" * 10, None),
        ("١" * 10, None),  # int() but not ASCII: would be stored as a second spelling
    ],
)
def test_normalize_isbn(raw: str, expected: str | None) -> None:
    assert normalize_isbn(raw) == expected


def test_normalize_isbn10_with_x_check_digit() -> None:
    assert normalize_isbn("0-8044-2957-X") == "9780804429573"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("24", 24),
        ("第24巻", 24),
        ("24巻", 24),
        ("(24)", 24),
        ("２４", 24),
        ("上", None),
        ("", None),
    ],
)
def test_parse_volume(raw: str, expected: int | None) -> None:
    assert parse_volume(raw) == expected


@pytest.mark.parametrize(
    "raw", ["2024年版", "99999999", "1000", "上巻", "2巻目", "Vol.3", "3 4", "(24", "1Q84"]
)
def test_parse_volume_rejects_non_volume_indexes(raw: str) -> None:
    assert parse_volume(raw) is None


def test_parse_volume_accepts_up_to_999() -> None:
    assert parse_volume("999") == 999
    assert parse_volume("（007）") == 7


@pytest.mark.parametrize(
    ("raw", "jan"),
    [
        ("4900000000023", "4900000000023"),
        (" 490-0000000023 ", "4900000000023"),
        ("４９０００００００００２３", "4900000000023"),
        ("49123456", "49123456"),
        ("4900000000024", None),  # check digit
        ("490000000002", None),  # 12 digits
        ("4900000000023x", None),
        ("", None),
    ],
)
def test_normalize_jan(raw: str, jan: str | None) -> None:
    assert normalize_jan(raw) == jan
