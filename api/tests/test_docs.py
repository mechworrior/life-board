"""Doc freshness: paths and make targets named in the agent docs must exist."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = [
    "AGENTS.md",
    "api/AGENTS.md",
    "web/AGENTS.md",
    "README.md",
    "docs/ROADMAP.md",
    "docs/OPERATIONS.md",
    "docs/WORKFLOW.md",
    "api/lifeboard/plugins/README.md",
    "web/plugins/README.md",
    ".claude/agents/reviewer.md",
    *sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob("docs/adr/*.md")),
    *sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob(".claude/skills/*/SKILL.md")),
]
ROOT_FILE_RE = re.compile(r"^(?:Makefile|\.env\.example|[A-Z]+\.md)$")


def _text(doc: str) -> str:
    return (ROOT / doc).read_text(encoding="utf-8")


def _looks_like_path(token: str) -> bool:
    """A backticked token worth checking: a root file, or a relative path with an extension,
    a trailing slash, or an existing top-level directory as its first segment."""
    if ROOT_FILE_RE.match(token) or re.fullmatch(r"[\w.-]+\.md", token):
        return True
    if "/" not in token or token.startswith("/") or ":" in token or re.search(r"[<>*{}$=]", token):
        return False
    first = token.split("/", 1)[0]
    return (
        token.endswith("/")
        or bool(re.search(r"\.\w+$", token))
        or (ROOT / first).is_dir()
        or first == ".."
    )


def _clean(raw: str) -> str:
    return re.sub(r"#.*$|:\d+$", "", raw)


def _paths(doc: str) -> set[str]:
    """Backticked path-like tokens, and the first token of each line of the Layout fence."""
    text = _text(doc)
    out = set()
    for raw in re.findall(r"`([^`\s]+)`", text):
        if (path := _clean(raw)) and _looks_like_path(path):
            out.add(path)
    for fence in re.findall(r"^## Layout\n+```[^\n]*\n(.*?)^```", text, re.M | re.S):
        for line in fence.splitlines():
            token = _clean(line.split()[0].split("<")[0]) if line.split() else ""
            if token and _looks_like_path(token):
                out.add(token)
    return out


def _links(doc: str) -> set[str]:
    """Every markdown link target that is not a URL or a bare anchor; relative to the doc."""
    targets = (t.split()[0] for t in re.findall(r"\]\(([^)\s][^)]*)\)", _text(doc)))
    local = [t for t in targets if "://" not in t and not t.startswith(("mailto:", "#"))]
    return {c for t in local if (c := _clean(t))}


def _bases(doc: str) -> list[Path]:
    """Where a path in `doc` may be relative to: its own directory, the repo root, and the
    `lifeboard` package for api docs (which write `core/json_body.py`)."""
    bases = [ROOT / Path(doc).parent, ROOT]
    if doc.startswith("api/"):
        bases.append(ROOT / "api" / "lifeboard")
    return bases


def _make_targets() -> set[str]:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Za-z][\w-]*):", makefile, re.M))


@pytest.mark.parametrize("doc", DOCS)
def test_named_paths_exist(doc: str) -> None:
    bases = _bases(doc)
    missing = [p for p in sorted(_paths(doc)) if not any((b / p).exists() for b in bases)]
    assert not missing, f"{doc} names paths that do not exist: {missing}"


@pytest.mark.parametrize("doc", DOCS)
def test_markdown_links_resolve(doc: str) -> None:
    base = ROOT / Path(doc).parent
    missing = [t for t in sorted(_links(doc)) if not (base / t).exists()]
    assert not missing, f"{doc} links to files that do not exist: {missing}"


@pytest.mark.parametrize("doc", DOCS)
def test_named_make_targets_exist(doc: str) -> None:
    # Commands in backticks or anywhere in an (indented) code fence; prose ("make it a hook")
    # and quotations are not targets.
    text = _text(doc)
    named: set[str] = set()
    for chain in re.findall(r"`make ([a-z][\w-]*(?:/[a-z][\w-]*)*)", text):
        named |= set(chain.split("/"))
    for fence in re.findall(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", text, re.M | re.S):
        for chain in re.findall(r"\bmake ([a-z][\w-]*(?:/[a-z][\w-]*)*)", fence):
            named |= set(chain.split("/"))
    missing = sorted(named - _make_targets())
    assert not missing, f"{doc} names make targets not in the Makefile: {missing}"


@pytest.mark.parametrize("claude_md", ["CLAUDE.md", "api/CLAUDE.md", "web/CLAUDE.md"])
def test_claude_md_only_imports_agents_md(claude_md: str) -> None:
    # Claude Code reads CLAUDE.md, not AGENTS.md, so each AGENTS.md needs this one-line import.
    assert _text(claude_md).strip() == "@AGENTS.md"


def test_severity_lines_match_workflow_and_reviewer() -> None:
    def lines(doc: str) -> list[str]:
        return re.findall(r"^\s*- (\*\*(?:Blocker|Should-fix|Nit):\*\*.*)$", _text(doc), re.M)

    workflow = lines("docs/WORKFLOW.md")
    assert len(workflow) == 3
    assert lines(".claude/agents/reviewer.md") == workflow


def test_agents_md_stays_short() -> None:
    assert len(_text("AGENTS.md").splitlines()) <= 200
