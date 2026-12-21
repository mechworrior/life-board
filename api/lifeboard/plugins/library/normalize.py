"""Text, name and ISBN normalization for matching and search."""

import re
import unicodedata

_STRIP = re.compile(r"[\s・·‧]")
_NAME_SEPARATORS = re.compile(r"[,、/]")
_HYPHENS = re.compile(r"[\s\-‐-―−]")


def normalize_text(s: str) -> str:
    """NFKC, casefold, drop whitespace and middle dots."""
    return _STRIP.sub("", unicodedata.normalize("NFKC", s).casefold())


def normalize_name(s: str) -> str:
    """normalize_text plus person-name separators removed."""
    return _NAME_SEPARATORS.sub("", normalize_text(s))


def normalize_yomi(s: str) -> str:
    """normalize_name plus hiragana folded to katakana."""
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in normalize_name(s))


def _isbn13_check(first12: str) -> str:
    total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(first12))
    return str((10 - total % 10) % 10)


def normalize_isbn(s: str) -> str | None:
    """Return a valid ISBN-13 for an ISBN-10 or ISBN-13 string, else None."""
    t = _HYPHENS.sub("", unicodedata.normalize("NFKC", s)).upper()
    if not t.isascii():  # isdigit() is also true of digits int() refuses
        return None
    if len(t) == 10 and t[:9].isdigit() and (t[9].isdigit() or t[9] == "X"):
        total = sum((10 - i) * int(c) for i, c in enumerate(t[:9]))
        total += 10 if t[9] == "X" else int(t[9])
        if total % 11:
            return None
        return "978" + t[:9] + _isbn13_check("978" + t[:9])
    if len(t) == 13 and t.isdigit() and _isbn13_check(t[:12]) == t[12]:
        return t
    return None


def normalize_jan(s: str) -> str | None:
    """A JAN (EAN-8 or EAN-13) with a valid check digit, else None. Spaces and hyphens go."""
    t = _HYPHENS.sub("", unicodedata.normalize("NFKC", s))
    if not (t.isascii() and t.isdigit() and len(t) in (8, 13)):
        return None
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(t[:-1])))
    return t if (10 - total % 10) % 10 == int(t[-1]) else None


_VOLUME_NUMBER = r"第?(\d{1,4})巻?"
_VOLUME = re.compile(rf"^(?:\(\s*{_VOLUME_NUMBER}\s*\)|{_VOLUME_NUMBER})$")
MAX_VOLUME = 999


def parse_volume(s: str) -> int | None:
    """Volume number of an index that is only a number: "24", "第24巻" or "(24)", up to 999."""
    m = _VOLUME.match(unicodedata.normalize("NFKC", s).strip())
    if not m:
        return None
    n = int(m.group(1) or m.group(2))
    return n if n <= MAX_VOLUME else None
