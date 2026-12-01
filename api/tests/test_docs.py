"""Doc freshness: paths and make targets named in the agent docs must exist."""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tracked_files() -> list[str] | None:
    """Tracked files (posix, repo-relative), or None when version control cannot say."""
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )  # fmt: skip
        if Path(top.stdout.strip()).resolve() != ROOT:
            return None
        done = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return [f for f in done.stdout.split("\0") if f]


TRACKED = _tracked_files()
TRACKED_SET = set(TRACKED or [])


def _glob_docs(name: str) -> list[str]:
    skip = {"node_modules", ".venv", ".git"}
    return sorted(
        p.relative_to(ROOT).as_posix()
        for p in ROOT.rglob(name)
        if not skip & set(p.relative_to(ROOT).parts)
    )


def _find(name: str) -> list[str]:
    if TRACKED is None:
        return _glob_docs(name)
    return sorted(f for f in TRACKED if f == name or f.endswith("/" + name))


CLAUDE_MDS = _find("CLAUDE.md")
DOCS = [
    *_find("AGENTS.md"),
    "README.md",
    "docs/ROADMAP.md",
    "docs/OPERATIONS.md",
    "docs/WORKFLOW.md",
    "api/lifeboard/plugins/README.md",
    "web/plugins/README.md",
    ".github/pull_request_template.md",
    ".claude/agents/reviewer.md",
    *sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob("docs/adr/*.md")),
    *sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob("docs/research/agent-first/*.md")),
    *sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob(".claude/skills/*/SKILL.md")),
]
# Research snapshots quote other projects' files and proposals that were never built; only
# these exact names are exempt, so any other stale name in them still fails.
SNAPSHOT_ALLOW = {
    "docs/research/agent-first/claude-guidance.md": {
        ".claude/CLAUDE.md",
        ".claude/commands/",
        ".claude/rules/",
        "MEMORY.md",
        "SPEC.md",
        "examples.md",
        "migrations/",
        "reference.md",
        "src/api/handlers/",
    },  # fmt: skip
    "docs/research/agent-first/ecosystem.md": {
        ".github/copilot-instructions.md",
        "AGENTS.override.md",
        "docs/ARCHITECTURE.md",
        "docs/plugins.md",
        "docs/runbook.md",
    },  # fmt: skip
    "docs/research/agent-first/plan.md": {"docs/plugins/authoring.md", "new-plugin"},
}
# One target, `a/b` for alternatives; not the left side of a `VAR=value` argument.
_TARGET = r"(?![a-z][\w-]*=)[a-z][\w-]*(?:/[a-z][\w-]*)*"
_CHAIN = rf"{_TARGET}(?:[ \t]+{_TARGET})*"
_ENV = r"(?:\w+=(?:\"[^\"]*\"|'[^']*'|\S*)[ \t]+)*"
# `make` as a command: at the start of a line (after `$ ` or a list marker, env assignments
# allowed) or after `&&`, `;`, `|` or `(`; in a backtick span; or in prose after "run", "never",
# "no" or a colon (first target only). A PROSE word ("make sure ...", "make e2e with ...") is
# not a target.
FENCE_MAKE_RE = re.compile(
    r"(?:^[ \t]*(?:(?:[-*]|\d+\.)[ \t]+)?(?:\$[ \t]+)?|(?:&&|;|\||\()[ \t]*)"
    rf"{_ENV}make ({_CHAIN})",
    re.M,
)
SPAN_MAKE_RE = re.compile(rf"`{_ENV}make ({_CHAIN})")
PROSE_MAKE_RE = re.compile(
    rf"(?:\b(?:[Rr]uns?|[Rr]unning|[Nn]ever|[Nn]o)\b|:)[ \t]+{_ENV}make ({_TARGET})"
)
PROSE = {
    "a", "after", "again", "an", "and", "as", "at", "before", "but", "by", "for", "from", "if",
    "in", "instead", "is", "it", "no", "not", "of", "on", "once", "only", "or", "so", "sure",
    "that", "the", "them", "then", "this", "to", "twice", "unless", "until", "when", "which",
    "while", "with", "your",
}  # fmt: skip


def _named_targets(text: str) -> set[str]:
    """Make targets named as commands in `text` (backticks, fences, `run make X` prose)."""
    named: set[str] = set()
    fences = re.findall(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", text, re.M | re.S)
    found = SPAN_MAKE_RE.findall(text) + PROSE_MAKE_RE.findall(text)
    found += [c for fence in fences for c in FENCE_MAKE_RE.findall(fence)]
    for chain in found:
        for word in chain.split():
            if word in PROSE:
                break
            named |= set(word.split("/"))
    return named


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


def _exists(base: Path, rel: str) -> bool:
    """In version control when it is available (a gitignored file is absent in CI);
    a directory counts when any tracked file is under it."""
    target = Path(os.path.normpath(base / rel))
    if TRACKED is None:
        return target.exists()
    try:
        key = target.relative_to(ROOT).as_posix()
    except ValueError:
        return False
    return key in TRACKED_SET or any(f.startswith(key + "/") for f in TRACKED_SET)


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
    allowed = SNAPSHOT_ALLOW.get(doc, set())
    missing = [p for p in sorted(_paths(doc) - allowed) if not any(_exists(b, p) for b in bases)]
    assert not missing, f"{doc} names paths that do not exist: {missing}"


@pytest.mark.parametrize("doc", DOCS)
def test_markdown_links_resolve(doc: str) -> None:
    base = ROOT / Path(doc).parent
    missing = [t for t in sorted(_links(doc)) if not _exists(base, t)]
    assert not missing, f"{doc} links to files that do not exist: {missing}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Run make e2ex with E2E_PORT=1", {"e2ex"}),
        ("a note: make e2ex", {"e2ex"}),
        ("`UV=x make e2ex`", {"e2ex"}),
        ('`UV="python -m uv" make test-api`', {"test-api"}),
        ("`make test e2ex`", {"test", "e2ex"}),
        ("Never run make up/down/zzz now", {"up", "down", "zzz"}),
        ("```\nmake test lint\n```", {"test", "lint"}),
        ("```\nmake sure the stack is up\n```", set()),
        ("```\n$ make sure\n```", set()),
        ("Run make sure the stack is up", set()),
        ("Make sure the stack is up", set()),
        ("Run make e2e with E2E_PORT=8301", {"e2e"}),
        ('`make migration m="x tables"`', {"migration"}),
        ("then make it a hook", set()),
    ],
)
def test_make_scanner(text: str, expected: set[str]) -> None:
    assert _named_targets(text) == expected


@pytest.mark.parametrize("doc", DOCS)
def test_named_make_targets_exist(doc: str) -> None:
    named = _named_targets(_text(doc))
    missing = sorted(named - _make_targets() - SNAPSHOT_ALLOW.get(doc, set()))
    assert not missing, f"{doc} names make targets not in the Makefile: {missing}"


@pytest.mark.parametrize("claude_md", CLAUDE_MDS)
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


@pytest.mark.parametrize(
    ("line", "targets"),
    [
        ("make up", ["up"]),
        ("  $ make down", ["down"]),
        ("- make logs", ["logs"]),
        ("1. make test", ["test"]),
        ("cd x && make lint", ["lint"]),
        ("make a; make b", ["a", "b"]),
        ("x | make c", ["c"]),
        ("(make d)", ["d"]),
        ("E2E_PORT=1 make e2e", ["e2e"]),
        ("make up/down/logs", ["up/down/logs"]),
        ("Then make sure you are on the head.", []),
        ("Reviewers make notes first.", []),
        ("to make upx work", []),
    ],
)
def test_fence_make_targets_are_commands_not_prose(line: str, targets: list[str]) -> None:
    assert FENCE_MAKE_RE.findall(line) == targets


@pytest.mark.skipif(TRACKED is None, reason="needs git")
def test_untracked_file_does_not_count_as_existing() -> None:
    probe = ROOT / "docs-untracked-probe.txt"
    probe.write_text("x")
    try:
        assert probe.exists()
        assert not _exists(ROOT, probe.name)
    finally:
        probe.unlink()
