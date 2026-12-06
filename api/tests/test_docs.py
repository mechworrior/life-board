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


def _glob_docs(name: str, root: Path = ROOT) -> list[str]:
    """Without git: every `name` under `root`, minus dependencies, build output and worktrees."""
    skip = {"node_modules", ".venv", ".git", "dist"}
    found = []
    for p in root.rglob(name):
        parts = p.relative_to(root).parts
        if not skip & set(parts) and parts[:2] != (".claude", "worktrees"):
            found.append("/".join(parts))
    return sorted(found)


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
        "init.sh",
        "examples.md",
        "migrations/",
        "reference.md",
        "src/api/handlers/",
    },  # fmt: skip
    "docs/research/agent-first/ecosystem.md": {
        ".aider.conf.yml",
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
# make options before the target: `-n`, `-j2`, `-j 2`, `-C dir`, `--directory dir`.
_OPTS = (
    r"(?:(?:(?:-[CfIoW]|--(?:directory|file|makefile|include-dir|old-file|what-if))[ \t]+\S+"
    r"|-j[ \t]+\d+|-{1,2}[A-Za-z][\w=./-]*)[ \t]+)*"
)
# `make` as a command: at the start of a line (after `$ ` or a list marker, env assignments
# allowed) or after `&&`, `;`, `|` or `(`; in a backtick span; or in prose after "run", "never",
# "no" or a colon (first target only; see WEAK_MAKE_RE). A PROSE word ("make sure ...",
# "make e2e with ...") is not a target.
FENCE_MAKE_RE = re.compile(
    r"(?:^[ \t]*(?:(?:[-*]|\d+\.)[ \t]+)?(?:\$[ \t]+)?|(?:&&|;|\||\()[ \t]*)"
    rf"{_ENV}make {_OPTS}({_CHAIN})",
    re.M,
)
SPAN_MAKE_RE = re.compile(rf"`{_ENV}make {_OPTS}({_CHAIN})")
RUN_MAKE_RE = re.compile(rf"\b(?:[Rr]uns?|[Rr]unning)\b[ \t]+{_ENV}make {_OPTS}({_TARGET})")
# After "never", "no" or a colon "make" is often a verb ("Never make changes"): the word counts
# only when it is a target or a near miss of one (see _near).
WEAK_MAKE_RE = re.compile(rf"(?:\b(?:[Nn]ever|[Nn]o)\b|:)[ \t]+{_ENV}make {_OPTS}({_TARGET})")
PROSE = {
    "a", "after", "again", "an", "and", "as", "at", "before", "but", "by", "for", "from", "if",
    "in", "instead", "is", "it", "no", "not", "of", "on", "once", "only", "or", "so", "sure",
    "that", "the", "them", "then", "this", "to", "twice", "unless", "until", "when", "which",
    "while", "with", "your",
}  # fmt: skip


def _lev(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def _near(word: str, targets: set[str]) -> bool:
    """A target, a target plus up to two characters, or a long word two edits from one."""
    return any(
        word == t
        or (word.startswith(t) and len(word) - len(t) <= 2)
        or (len(word) >= 5 and _lev(word, t) <= 2)
        for t in targets
    )


def _named_targets(text: str) -> set[str]:
    """Make targets named as commands in `text` (backticks, fences, `run make X` prose)."""
    named: set[str] = set()
    targets = _make_targets()
    for word in WEAK_MAKE_RE.findall(text):
        if word not in PROSE and any(_near(part, targets) for part in word.split("/")):
            named |= set(word.split("/"))
    fences = re.findall(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", text, re.M | re.S)
    found = SPAN_MAKE_RE.findall(text) + RUN_MAKE_RE.findall(text)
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


BARE_RE = re.compile(
    r"[\w.-]+\.(?:py|ts|tsx|js|mjs|json|jsonc|ya?ml|toml|md|txt|css|html|sh|lock|ini|cfg)"
)


def _looks_like_path(token: str, bases: list[Path]) -> bool:
    """A backticked token worth checking: a root file, a bare file name, or a relative path
    with an extension, a trailing slash, or a first segment that exists under one of `bases`."""
    if ROOT_FILE_RE.match(token) or BARE_RE.fullmatch(token):
        return True
    if "/" not in token or token.startswith("/") or ":" in token or re.search(r"[<>*{}$=]", token):
        return False
    first = token.split("/", 1)[0]
    return (
        token.endswith("/")
        or bool(re.search(r"\.\w+$", token))
        or any((b / first).is_dir() for b in bases)
        or first == ".."
    )


def _clean(raw: str) -> str:
    return re.sub(r"#.*$|:\d+$", "", raw)


def _paths(doc: str) -> set[str]:
    """Backticked path-like tokens, and the first token of each line of the Layout fence."""
    text = _text(doc)
    bases = _bases(doc)
    out = set()
    for raw in re.findall(r"`([^`\s]+)`", text):
        if (path := _clean(raw)) and _looks_like_path(path, bases):
            out.add(path)
    for fence in re.findall(r"^## Layout\n+```[^\n]*\n(.*?)^```", text, re.M | re.S):
        for line in fence.splitlines():
            token = _clean(line.split()[0].split("<")[0]) if line.split() else ""
            if token and _looks_like_path(token, bases):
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


def _resolves(bases: list[Path], path: str) -> bool:
    """Exists under a base; a bare file name (no slash) may be tracked anywhere."""
    return any(_exists(b, path) for b in bases) or ("/" not in path and bool(_find(path)))


def _make_targets() -> set[str]:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Za-z][\w-]*):", makefile, re.M))


@pytest.mark.parametrize("doc", DOCS)
def test_named_paths_exist(doc: str) -> None:
    bases = _bases(doc)
    allowed = SNAPSHOT_ALLOW.get(doc, set())
    missing = [p for p in sorted(_paths(doc) - allowed) if not _resolves(bases, p)]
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
        ("Never make changes to the live stack", set()),
        ("There is no make target for it", set()),
        ("Note: make backups first", set()),
        ("Note: make e2ex", {"e2ex"}),
        ("`make -n bogus`", {"bogus"}),
        ("`make -j2 bogus`", {"bogus"}),
        ("`make -j 2 bogus`", {"bogus"}),
        ("`make -C dir bogus`", {"bogus"}),
        ("`make --directory=x bogus`", {"bogus"}),
        ("```\nmake -n bogus\n```", {"bogus"}),
        ("```\nmake -C dir -j2 bogus\n```", {"bogus"}),
        ("Run make -n bogus", {"bogus"}),
    ],
)
def test_make_scanner(text: str, expected: set[str]) -> None:
    assert _named_targets(text) == expected


@pytest.mark.parametrize(
    ("token", "ok"),
    [
        ("test_docs.py", True),
        ("biome.json", True),
        ("no_such_file_anywhere.py", False),
        ("tests/no_such_file_anywhere.py", False),
    ],
)
def test_bare_names_resolve_anywhere_tracked(token: str, ok: bool) -> None:
    assert _resolves([ROOT], token) == ok


def test_slash_path_counts_when_a_doc_base_has_its_first_segment() -> None:
    api = [ROOT / "api", ROOT]
    assert _looks_like_path("migrations/versions", api)
    assert not _looks_like_path("migrations/versions", [ROOT])


def test_fallback_glob_skips_worktrees_and_build_output(tmp_path: Path) -> None:
    for where in ("", "web", ".claude/worktrees/x", "web/dist", "node_modules/p"):
        (tmp_path / where).mkdir(parents=True, exist_ok=True)
        (tmp_path / where / "CLAUDE.md").write_text("@AGENTS.md\n")
    assert _glob_docs("CLAUDE.md", tmp_path) == ["CLAUDE.md", "web/CLAUDE.md"]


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
