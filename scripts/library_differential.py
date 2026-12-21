"""Random differential test: matching.py and matching.ts must answer the same.

Makes random libraries (books, figures and goods in every status) and random questions, takes the
server's answer from matching.py, then has matching.ts answer the same file. Prints how many
questions agreed. Run from the repo root:

    cd api && python -m uv run python ../scripts/library_differential.py [cases] [seed]
    (default 1500 libraries, seed 1; the same number again of dense ones, see make_dense_item)

`make test` skips the TypeScript side; this script sets DIFF_CASES for it.
"""

import json
import os
import random
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

from lifeboard.plugins.library.matching import check_owned  # noqa: E402
from lifeboard.plugins.library.models import LibraryItem  # noqa: E402

NOW = datetime(2026, 1, 1, tzinfo=UTC)
JANS = ["4900000000023", "4900000000030", "4500000000018", "49123456", "4912345670128"]
ISBNS = ["9784065411100", "9784065390924", "9784088820002"]
TITLES = [
    "フリーレン 1/7スケールフィギュア",
    "フリーレン",
    "フェルン 1/7",
    "ねんどろいど フリーレン",
    "アクリルスタンド",
    "缶バッジ",
    "ONE PIECE 1",
    "ONE PIECE 2",
    "ONE PIECE",
    "シャングリラ・フロンティア 24",
]
SERIES = [None, None, "ONE PIECE", "シャングリラ・フロンティア"]
MAKERS = [None, None, "Good Smile", "Kotobukiya", "good smile"]
LINES = [None, None, "Nendoroid", "figma", "POP UP PARADE"]
NAMES = ["フリーレン", "フェルン", "シュタルク", "ヒンメル"]
EDITIONS = [None, None, None, "限定版", "再販", "初回版"]
TYPES = [None, "acrylic stand", "can badge", "keychain"]
STATUSES = ["owned"] * 4 + ["lent", "wishlist", "preordered", "gone", "cancelled"]


def make_item(rng: random.Random, n: int) -> dict:
    kind = rng.choice(["book", "figure", "goods", "figure", "goods"])
    item: dict = {"id": f"i{n}", "kind": kind, "status": rng.choice(STATUSES)}
    item["title"] = rng.choice(TITLES)
    item["edition"] = rng.choice(EDITIONS)
    if rng.random() < 0.1:
        item["deleted"] = True
    if kind == "book":
        item["isbn13"] = rng.choice([None, *ISBNS])
        item["series"] = rng.choice(SERIES)
        item["series_index"] = rng.choice([None, "1", "2", "24"]) if item["series"] else None
        return item
    item["jan"] = rng.choice([None, *JANS])
    item["franchise"] = rng.choice([None, "葬送のフリーレン"])
    attrs: dict = {}
    if rng.random() < 0.6:
        attrs["maker"] = rng.choice(MAKERS[2:])
    if kind == "figure" and rng.random() < 0.5:
        attrs["line"] = rng.choice(LINES[2:])
    if kind == "goods" and rng.random() < 0.7:
        attrs["type"] = rng.choice(TYPES[1:])
    if rng.random() < 0.6:
        attrs["characters"] = rng.sample(NAMES, rng.randint(0, 2))
    if rng.random() < 0.25:
        attrs["blind"] = True
    if rng.random() < 0.25:
        attrs["set_of"] = rng.choice([1, 2, 6])
    item["attrs"] = attrs
    return item


def make_ask(rng: random.Random) -> dict:
    ask: dict = {}
    roll = rng.random()
    if roll < 0.35:
        ask["jan"] = rng.choice([*JANS, " 490-0000000023", "4900000000024"])
        if rng.random() < 0.7:
            ask["kind"] = rng.choice(["figure", "goods", "book"])
    elif roll < 0.8:
        ask["kind"] = rng.choice(["figure", "goods"])
        ask["title"] = rng.choice(TITLES + ["", "  "])
        if rng.random() < 0.4:
            ask["maker"] = rng.choice(MAKERS[2:])
        if rng.random() < 0.3:
            ask["line"] = rng.choice(LINES[2:])
        if rng.random() < 0.4:
            ask["characters"] = rng.sample(NAMES, rng.randint(1, 2))
        if rng.random() < 0.3:
            ask["goods_type"] = rng.choice(TYPES[1:])
        if rng.random() < 0.3:
            ask["edition"] = rng.choice(EDITIONS[3:])
        if rng.random() < 0.2:
            ask["jan"] = rng.choice(JANS)
    else:
        # One or the other, as the sheets ask: an ISBN and a title together can answer
        # "different edition", which needs the server's lookup (ADR 0017).
        if rng.random() < 0.4:
            ask["isbn"] = rng.choice(ISBNS)
        else:
            ask["title"] = rng.choice(TITLES)
        if rng.random() < 0.2:
            ask["kind"] = "book"
    return ask


# The dense libraries draw from a handful of names, so that blind boxes, sets, shared JANs and
# questions that name both a JAN and a title meet often (issue 27; the random ones rarely do).
DENSE_JANS = ["4900000000023", "4900000000030", "4900000000047"]
DENSE_TITLES = ["Frieren Figure", "Fern Figure"]
DENSE_NAMES = ["Frieren", "Fern"]
DENSE_STATUSES = ["owned"] * 3 + ["lent", "wishlist", "preordered", "gone", "cancelled"]


def make_dense_item(rng: random.Random, n: int) -> dict:
    item: dict = {
        "id": f"d{n}",
        "kind": rng.choice(["figure", "goods"]),
        "status": rng.choice(DENSE_STATUSES),
        "title": rng.choice(DENSE_TITLES),
        "jan": rng.choice([None, *DENSE_JANS]),
    }
    if rng.random() < 0.15:
        item["deleted"] = True
    if rng.random() < 0.2:
        item["edition"] = "再販"
    attrs: dict = {}
    if rng.random() < 0.3:
        attrs["blind"] = True
    if rng.random() < 0.3:
        attrs["set_of"] = rng.choice([1, 6])
    if rng.random() < 0.6:
        attrs["characters"] = rng.sample(DENSE_NAMES, rng.randint(0, 2))
    if rng.random() < 0.3:
        attrs["maker"] = rng.choice(["Good Smile", "Kotobukiya"])
    item["attrs"] = attrs
    return item


def make_dense_ask(rng: random.Random) -> dict:
    ask: dict = {}
    if rng.random() < 0.85:
        ask["kind"] = rng.choice(["figure", "goods"])
        ask["title"] = rng.choice(DENSE_TITLES)
    if rng.random() < 0.75:
        ask["jan"] = rng.choice([*DENSE_JANS, "4900000000054", "4900000000024"])
    if rng.random() < 0.3:
        ask["characters"] = rng.sample(DENSE_NAMES, rng.randint(1, 2))
    if rng.random() < 0.15:
        ask["edition"] = "再販"
    if rng.random() < 0.15:
        ask["maker"] = rng.choice(["Good Smile", "Kotobukiya"])
    return ask or {"jan": DENSE_JANS[0]}


def python_items(raw: list[dict]) -> list[LibraryItem]:
    out = []
    for r in raw:
        fields = {k: v for k, v in r.items() if k not in ("deleted", "id", "status")}
        deleted = NOW if r.get("deleted") else None
        out.append(
            LibraryItem(
                id=r["id"],
                status=r["status"],
                created_at=NOW,
                updated_at=NOW,
                received_at=NOW,
                deleted_at=deleted,
                **fields,
            )
        )
    return out


def main() -> int:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 1500
    rng = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    cases = []
    asked = 0
    for dense in [False] * count + [True] * count:
        raw = [(make_dense_item if dense else make_item)(rng, n) for n in range(rng.randint(0, 7))]
        items = python_items(raw)
        asks = []
        for _ in range(8):
            ask = (make_dense_ask if dense else make_ask)(rng)
            result = check_owned(items, **ask)
            asks.append({**ask, "verdict": result.verdict, "matches": result.matches})
        asked += len(asks)
        cases.append({"items": raw, "asks": asks})
    verdicts: dict[str, int] = {}
    for case in cases:
        for ask in case["asks"]:
            verdicts[ask["verdict"]] = verdicts.get(ask["verdict"], 0) + 1
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cases.json"
        path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
        print(
            f"{asked} questions over {count} random and {count} dense libraries; "
            f"python verdicts {verdicts}"
        )
        env = {**os.environ, "DIFF_CASES": str(path)}
        done = subprocess.run(
            ["pnpm", "exec", "vitest", "run", "src/matching.differential.test.ts"],
            cwd=ROOT / "web" / "plugins" / "library",
            env=env,
            shell=os.name == "nt",
        )
    return done.returncode


if __name__ == "__main__":
    raise SystemExit(main())
