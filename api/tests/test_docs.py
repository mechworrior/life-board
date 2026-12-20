"""Doc freshness: file paths, markdown links and make targets named in the docs must exist."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tracked_files(root: Path = ROOT) -> list[str] | None:
    """Tracked files (posix, repo-relative), or None when version control cannot say."""
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=root, capture_output=True, text=True, check=True,
        )  # fmt: skip
        if Path(top.stdout.strip()).resolve() != root.resolve():
            return None
        done = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True, check=True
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
    "web/api-client/README.md",
    "docs/ROADMAP.md",
    "docs/OPERATIONS.md",
    "docs/WORKFLOW.md",
    "docs/plugins/authoring.md",
    "docs/plugins/food-and-fitness.md",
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
    "docs/research/agent-first/plan.md": {
        "api/lifeboard/plugins/dummy/router.py",  # example path; `<id>` is read as dummy
    },
}
# Only backtick spans and fenced command lines are scanned for `make`; a target mentioned in
# prose must be in backticks. A target is `a` or `a/b` (alternatives); `VAR=value` arguments and
# options (`-n`, `-j2`, `-j 2`, `-C dir`) are skipped; `&&`, `||`, `;`, `|`, `(`, `)` end a command.
_TARGET_RE = re.compile(r"[a-z][\w-]*(?:/[a-z][\w-]*)*")
_TOKEN_RE = re.compile(r"(?:[^\s;|()&\"']|\"[^\"]*\"|'[^']*')+|&&|\|\||[;|()]")
_OPS = {"&&", "||", ";", "|", "(", ")"}
_ARG_OPTS = {
    "-C", "-f", "-I", "-o", "-W", "--directory", "--file", "--makefile", "--include-dir",
    "--old-file", "--what-if",
}  # fmt: skip
_NUM_OPTS = {"-j", "-l", "--jobs", "--load-average"}
_ASSIGN_RE = re.compile(r"\w+=")
_WRAPPERS = {"env", "time"}  # may stand before `make` in a command
_LINE_START_RE = re.compile(r"\$|[-*]|\d+\.")
# A word that ends the target chain of a command that starts with `make` ("make sure ...").
PROSE = {
    "a", "after", "again", "an", "and", "as", "at", "before", "but", "by", "for", "from", "if",
    "in", "instead", "is", "it", "no", "not", "of", "on", "once", "only", "or", "so", "sure",
    "that", "the", "them", "then", "this", "to", "twice", "unless", "until", "when", "which",
    "while", "with", "your",
}  # fmt: skip
_FENCE_RE = re.compile(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", re.M | re.S)
_SPAN_RE = re.compile(r"`((?:[^`\n]|\n(?![ \t]*\n))+)`")


def _command_targets(command: str, *, line: bool = False) -> list[str]:
    """Target words of each `make` command in a span or fenced line (`line`: skip `$ `, `- `)."""
    chains: list[str] = []
    tokens = _TOKEN_RE.findall(command)
    i, at_start = 0, True
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if tok in _OPS:
            at_start = True
        elif (
            not at_start
            or _ASSIGN_RE.match(tok)
            or tok in _WRAPPERS
            or (line and _LINE_START_RE.fullmatch(tok))
        ):
            continue
        elif tok != "make":
            at_start = False
        else:
            at_start = False
            while i < len(tokens) and tokens[i] not in _OPS:
                tok = tokens[i]
                if tok in _ARG_OPTS or (
                    tok in _NUM_OPTS and i + 1 < len(tokens) and tokens[i + 1].isdecimal()
                ):
                    i += 1
                elif tok.startswith("-") or _ASSIGN_RE.match(tok):
                    pass
                elif _TARGET_RE.fullmatch(tok) and tok not in PROSE:
                    chains.append(tok)
                else:
                    break
                i += 1
    return chains


def _named_targets(text: str) -> set[str]:
    """Make targets named in backtick spans and in the lines of fenced blocks."""
    body = re.sub(r"^[ \t]*```.*$", "", text, flags=re.M)
    commands = [(span, False) for span in _SPAN_RE.findall(body)]
    commands += [(ln, True) for fence in _FENCE_RE.findall(text) for ln in fence.splitlines()]
    return {
        part
        for command, line in commands
        for word in _command_targets(command, line=line)
        for part in word.split("/")
    }


ROOT_FILE_RE = re.compile(r"^(?:Makefile|\.env\.example|[A-Z]+\.md)$")


def _text(doc: str) -> str:
    return (ROOT / doc).read_text(encoding="utf-8")


BARE_RE = re.compile(
    r"Dockerfile|Caddyfile|"
    r"[\w.-]+\.(?:py|ts|tsx|js|mjs|json|jsonc|ya?ml|toml|md|txt|css|html|sh|lock|ini|cfg)"
)
PLACEHOLDER = ("<id>", "dummy")  # a plugin path with `<id>` is checked as the `dummy` plugin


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
    return re.sub(r"#.*$|::.*$|:\d+(-\d+)?$", "", raw)


def _paths(doc: str) -> set[str]:
    """Backticked path-like tokens, plus in the Layout fence the first token of each line and
    every file name in its description column (`<id>` read as `dummy`)."""
    text = _text(doc)
    bases = _bases(doc)
    out = set()

    def add(raw: str) -> None:
        if (path := _clean(raw.replace(*PLACEHOLDER))) and _looks_like_path(path, bases):
            out.add(path)

    for raw in re.findall(r"`([^`\s]+)`", text):
        add(raw)
    for fence in re.findall(r"^## Layout\n+```[^\n]*\n(.*?)^```", text, re.M | re.S):
        for line in fence.splitlines():
            first, _, rest = line.strip().partition(" ")
            add(first)
            for word in rest.replace(",", " ").split():
                if BARE_RE.fullmatch(word := word.strip(";()")):
                    add(word)
    return out


def _links(doc: str) -> set[str]:
    """Every markdown link target that is not a URL or a bare anchor (see _link_exists)."""
    targets = (t.split()[0] for t in re.findall(r"\]\(([^)\s][^)]*)\)", _text(doc)))
    local = [t for t in targets if "://" not in t and not t.startswith(("mailto:", "#"))]
    return {c for t in local if (c := _clean(t))}


def _exists(base: Path, rel: str) -> bool:
    """On disk and, when git can say, tracked (a gitignored file is absent in CI, a `mv` not yet
    staged leaves the old name tracked); a directory needs a tracked file under it."""
    target = Path(os.path.normpath(base / rel))
    if not target.exists():
        return False
    if TRACKED is None:
        return True
    try:
        key = target.relative_to(ROOT).as_posix()
    except ValueError:
        return False
    return key in TRACKED_SET or any(f.startswith(key + "/") for f in TRACKED_SET)


def _link_exists(doc_dir: Path, target: str) -> bool:
    """A link starting with `/` is relative to the repo root (as on GitHub), else to the doc."""
    if target.startswith("/"):
        return _exists(ROOT, target.lstrip("/"))
    return _exists(doc_dir, target)


def _bases(doc: str) -> list[Path]:
    """Where a path in `doc` may be relative to: its own directory, the repo root, and the
    `lifeboard` package for api docs (which write `core/json_body.py`)."""
    bases = [ROOT / Path(doc).parent, ROOT]
    if doc.startswith("api/"):
        bases.append(ROOT / "api" / "lifeboard")
    return bases


def _resolves(bases: list[Path], path: str) -> bool:
    """Exists under a base; a bare file name (no slash) may exist anywhere tracked."""
    return any(_exists(b, path) for b in bases) or (
        "/" not in path and any(_exists(ROOT, f) for f in _find(path))
    )


def _make_targets() -> set[str]:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Za-z][\w-]*):", makefile, re.M))


@pytest.mark.parametrize("doc", DOCS)
def test_named_paths_exist(doc: str) -> None:
    bases = _bases(doc)
    allowed = SNAPSHOT_ALLOW.get(doc, set())
    missing = [p for p in sorted(_paths(doc) - allowed) if not _resolves(bases, p)]
    assert not missing, f"{doc} names paths that are missing or not git-added: {missing}"


@pytest.mark.parametrize("doc", DOCS)
def test_markdown_links_resolve(doc: str) -> None:
    base = ROOT / Path(doc).parent
    missing = [t for t in sorted(_links(doc)) if not _link_exists(base, t)]
    assert not missing, f"{doc} links to files that do not exist: {missing}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("`UV=x make e2ex`", {"e2ex"}),
        ("`env UV=x make chekx`", {"chekx"}),
        ("```\ntime make chekx\n```", {"chekx"}),
        ('`UV="python -m uv" make test-api`', {"test-api"}),
        ("`make test e2ex`", {"test", "e2ex"}),
        ("`make up/down/zzz`", {"up", "down", "zzz"}),
        ("```\nmake test lint\n```", {"test", "lint"}),
        ("```\nmake sure the stack is up\n```", set()),
        ("```\n$ make sure\n```", set()),
        ('`make migration m="x tables"`', {"migration"}),
        ("`make -n bogus`", {"bogus"}),
        ("`make -j2 bogus`", {"bogus"}),
        ("`make -j 2 bogus`", {"bogus"}),
        ("`make -C dir bogus`", {"bogus"}),
        ("`make --directory=x bogus`", {"bogus"}),
        ("`make UV=x bogus`", {"bogus"}),
        ("`make E2E_PORT=8323 bogus`", {"bogus"}),
        ("`cd api && make bogus`", {"bogus"}),
        ("`a; make b | make c`", {"b", "c"}),
        ("```\nmake -n bogus\n```", {"bogus"}),
        ("```\nmake -l 2 bogus\n```", {"bogus"}),
        ("```\nmake -C dir -j2 bogus\n```", {"bogus"}),
        ("```sh\n$ make bogus  # comment\n```", {"bogus"}),
        ("Never make tests depend on the network.", set()),
        ("No make builds", set()),
        ("Note: make backups", set()),
        ("Never make changes", set()),
        ("Run make e2ex with E2E_PORT=1", set()),
        ("Run `make e2ex` with E2E_PORT=1", {"e2ex"}),
        ("Never run `make up` or `make down`.", {"up", "down"}),
    ],
)
def test_make_scanner_reads_only_spans_and_fences(text: str, expected: set[str]) -> None:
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


def _agents_without_claude(files: list[str]) -> list[str]:
    """Each AGENTS.md needs a sibling CLAUDE.md, which Claude Code reads instead."""
    have = set(files)
    return [
        f for f in files if f.rsplit("/", 1)[-1] == "AGENTS.md" and f[:-9] + "CLAUDE.md" not in have
    ]


def test_every_agents_md_has_a_claude_md() -> None:
    assert not _agents_without_claude(_find("AGENTS.md") + _find("CLAUDE.md"))


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize("with_claude", [False, True])
def test_tracked_agents_md_without_claude_md_is_found(tmp_path: Path, with_claude: bool) -> None:
    (tmp_path / "deploy").mkdir()
    names = ["AGENTS.md", "CLAUDE.md", "deploy/AGENTS.md"]
    for name in names + (["deploy/CLAUDE.md"] if with_claude else []):
        (tmp_path / name).write_text("@AGENTS.md\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    files = _tracked_files(tmp_path)
    assert files is not None
    assert _agents_without_claude(files) == ([] if with_claude else ["deploy/AGENTS.md"])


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
        ("make x; make y", ["x", "y"]),
        ("x | make c", ["c"]),
        ("(make d)", ["d"]),
        ("E2E_PORT=1 make e2e", ["e2e"]),
        ("make up/down/logs", ["up/down/logs"]),
        ("make e2e   # then make zzz", ["e2e"]),
        ("Then make sure you are on the head.", []),
        ("Reviewers make notes first.", []),
        ("to make upx work", []),
    ],
)
def test_fenced_line_make_targets_are_commands_not_prose(line: str, targets: list[str]) -> None:
    assert _command_targets(line, line=True) == targets


@pytest.mark.parametrize(
    ("token", "ok"),
    [
        ("Dockerfile", True),
        ("Caddyfile", True),
        ("Nofile", False),
        ("deploy/docker/Caddyfile", False),
    ],
)
def test_extensionless_names_are_bare_file_names(token: str, ok: bool) -> None:
    assert bool(BARE_RE.fullmatch(token)) == ok


def test_layout_description_names_are_checked() -> None:
    doc = "AGENTS.md"
    assert {"Dockerfile", "compose.yml", "Caddyfile"} <= _paths(doc)


@pytest.mark.parametrize(
    ("target", "ok"),
    [
        ("/Makefile", True),
        ("/docs/ROADMAP.md", True),
        ("/no/such/file.md", False),
        ("ROADMAP.md", True),
        ("Makefile", False),
    ],
)
def test_link_starting_with_slash_resolves_from_the_repo_root(target: str, ok: bool) -> None:
    assert _link_exists(ROOT / "docs", target) == ok


def test_id_placeholder_paths_are_checked_as_dummy() -> None:
    assert "web/plugins/dummy/src/index.ts" in _paths("web/plugins/README.md")


@pytest.mark.skipif(TRACKED is None, reason="needs git")
def test_untracked_file_does_not_count_as_existing() -> None:
    probe = ROOT / "docs-untracked-probe.txt"
    probe.write_text("x")
    try:
        assert probe.exists()
        assert not _exists(ROOT, probe.name)
    finally:
        probe.unlink()


@pytest.mark.skipif(TRACKED is None, reason="needs version control")
def test_tracked_but_missing_file_does_not_count_as_existing() -> None:
    TRACKED_SET.add("docs/moved-away-probe.md")  # what an unstaged `mv` leaves in the index
    try:
        assert not _exists(ROOT, "docs/moved-away-probe.md")
    finally:
        TRACKED_SET.discard("docs/moved-away-probe.md")


@pytest.mark.parametrize(
    "ref", ["x/nope.py::test_a", "x/nope.py:10-20", "x/nope.py:10", "x/nope.py#L1"]
)
def test_a_reference_into_a_file_is_checked_as_the_file(ref: str) -> None:
    assert _clean(ref) == "x/nope.py"
