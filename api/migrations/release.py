"""Maintain migrations/released.txt (stdlib only; alembic never loads this file).

python migrations/release.py line [FILE_OR_REVISION ...] [--write]
    print (or append, with --write) the released.txt lines for unlisted migrations
python migrations/release.py check GIT_REF
    fail if any row of released.txt at GIT_REF is missing or changed here (additions only)
"""

import hashlib
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RELEASED = HERE / "released.txt"
VERSIONS = HERE / "versions"


def rows(text: str) -> list[str]:
    """Data rows, whitespace-normalised, comments and blanks ignored."""
    return [
        " ".join(ln.split()) for ln in text.splitlines() if ln.strip() and not ln.startswith("#")
    ]


def line_for(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    revision = re.search(r"^revision\b[^=]*=\s*['\"](\w+)['\"]", path.read_text("utf-8"), re.M)
    if not revision:
        sys.exit(f"no revision id in {path.name}")
    return f"{revision.group(1)} {digest}  {path.name}"


def cmd_line(args: list[str]) -> int:
    write = "--write" in args
    wanted = [a for a in args if a != "--write"]
    listed = {r.split()[2]: r for r in rows(RELEASED.read_text("utf-8"))}
    files = sorted(VERSIONS.glob("*.py"))
    if wanted:
        files = [
            f for f in files if any(w in (f.name, str(f)) or f"_{w}_" in f.name for w in wanted)
        ]
        if not files:
            sys.exit(f"no migration matches {wanted}")
    lines = [line_for(f) for f in files if f.name not in listed]
    for line in lines:
        print(line)
    if write and lines:
        text = RELEASED.read_text("utf-8")
        body = text + ("" if text.endswith("\n") else "\n") + "\n".join(lines) + "\n"
        with RELEASED.open("w", encoding="utf-8", newline="\n") as f:  # LF on Windows too
            f.write(body)
    stale = [f.name for f in files if f.name in listed and listed[f.name] != rows(line_for(f))[0]]
    for name in stale:
        print(
            f"{name} differs from its released.txt line. If the line is on main, restore the file "
            "and add a new revision; if not, delete the line and run this again",
            file=sys.stderr,
        )
    return 1 if stale else 0


def cmd_check(ref: str) -> int:
    known = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        capture_output=True, cwd=HERE,
    )  # fmt: skip
    if known.returncode != 0:
        print(f"unknown git ref {ref!r}", file=sys.stderr)
        return 2
    shown = subprocess.run(
        ["git", "show", f"{ref}:api/migrations/released.txt"],
        capture_output=True, text=True, cwd=HERE,
    )  # fmt: skip
    if shown.returncode != 0:
        print(f"released.txt does not exist at {ref}: nothing to check")
        return 0
    now = set(rows(RELEASED.read_text("utf-8")))
    gone = [r for r in rows(shown.stdout) if r not in now]
    if gone:
        print(f"released.txt may only gain lines; these rows from {ref} were changed or removed:")
        print("\n".join(f"  {r}" for r in gone))
        return 1
    print(f"released.txt keeps every row from {ref}")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["line"]:
        return cmd_line(argv[1:])
    if len(argv) == 2 and argv[0] == "check":
        return cmd_check(argv[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
