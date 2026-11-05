"""Doc freshness: paths and make targets named in the agent docs must exist."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ["AGENTS.md", "api/AGENTS.md", "web/AGENTS.md", "README.md"]
PATH_RE = re.compile(
    r"^(?:(?:api|web|docs|deploy|\.claude|\.github|lifeboard|tests|migrations|\.\.)/[\w.<>/*-]*|Makefile|\.env\.example|\.\./[\w.-]+|[\w-]+\.md)$"
)


def _text(doc: str) -> str:
    return (ROOT / doc).read_text(encoding="utf-8")


def _paths(doc: str) -> set[str]:
    text = _text(doc)
    found = set(re.findall(r"`([^`\s]+)`", text))
    found |= {t.split()[0] for t in re.findall(r"\]\(([^)]+)\)", text)}
    out = set()
    for raw in found:
        path = re.sub(r"#.*$|:\d+$", "", raw)
        if PATH_RE.match(path) and not re.search(r"[<*]", path):
            out.add(path)
    return out


def _make_targets() -> set[str]:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Za-z][\w-]*):", makefile, re.M))


@pytest.mark.parametrize("doc", DOCS)
def test_named_paths_exist(doc: str) -> None:
    base = ROOT / Path(doc).parent
    missing = [
        p for p in sorted(_paths(doc)) if not (ROOT / p).exists() and not (base / p).exists()
    ]
    assert not missing, f"{doc} names paths that do not exist: {missing}"


@pytest.mark.parametrize("doc", DOCS)
def test_named_make_targets_exist(doc: str) -> None:
    named = set(re.findall(r"\bmake ([a-z][\w-]*)", _text(doc)))
    missing = sorted(named - _make_targets())
    assert not missing, f"{doc} names make targets not in the Makefile: {missing}"


def test_claude_md_only_imports_agents_md() -> None:
    assert _text("CLAUDE.md").strip() == "@AGENTS.md"


def test_agents_md_stays_short() -> None:
    assert len(_text("AGENTS.md").splitlines()) <= 200
