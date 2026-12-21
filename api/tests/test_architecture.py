"""Machine-enforced architecture rules (see CLAUDE.md)."""

import ast
import asyncio
import hashlib
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import traceback
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional, get_args, get_origin

import httpx
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import BaseModel

from lifeboard.core.db import SCHEMA_HEAD
from lifeboard.core.registry import PLUGINS
from lifeboard.main import app

API_DIR = Path(__file__).resolve().parent.parent
PLUGINS_DIR = API_DIR / "lifeboard" / "plugins"
CORE_DIR = API_DIR / "lifeboard" / "core"
RELEASED = API_DIR / "migrations" / "released.txt"
PLUGIN_PREFIX = "lifeboard.plugins"

# Routes under /api that may lack a response_model, with the reason. None today.
RESPONSE_MODEL_EXEMPT: dict[str, str] = {}


def _package_of(path: Path) -> list[str]:
    """The dotted package a module lives in, as parts (an __init__ is its own package)."""
    return list(path.relative_to(API_DIR).parent.parts)


def _imported_modules(path: Path) -> set[str]:
    return _imports_in(path.read_text(encoding="utf-8"), _package_of(path))


def _imports_in(source: str, package: list[str]) -> set[str]:
    """Absolute dotted names a module in `package` imports, relative imports resolved.

    `from a import b` yields `a` and `a.b`, since `b` may be a submodule.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                keep = len(package) - (node.level - 1)
                base = package[:keep] if keep > 0 else ["<outside>"]
                module = ".".join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def _touches_plugins(module: str) -> bool:
    return module == PLUGIN_PREFIX or module.startswith(f"{PLUGIN_PREFIX}.")


def _foreign_plugin_imports(own: str, modules: set[str]) -> list[str]:
    """What plugin `own` imports from other plugins or the plugins package itself."""
    mine = f"{PLUGIN_PREFIX}.{own}"
    return sorted(
        m for m in modules if _touches_plugins(m) and m != mine and not m.startswith(f"{mine}.")
    )


@pytest.mark.parametrize(
    ("source", "bad"),
    [
        ("import lifeboard.plugins as _p", True),
        ("from lifeboard import plugins as _p", True),
        ("from lifeboard.plugins import github", True),
        ("import lifeboard.plugins.github.router", True),
        ("from ..github import router", True),
        ("from .. import github", True),
        ("from lifeboard.plugins.library import tables", False),
        ("import lifeboard.plugins.library.tables", False),
        ("from . import tables", False),
        ("from .tables import Book", False),
        ("from lifeboard.core.plugin import ServerPlugin", False),
        ("import lifeboard.plugins_extra", False),
    ],
)
def test_foreign_plugin_imports(source: str, bad: bool) -> None:
    package = ["lifeboard", "plugins", "library"]
    assert bool(_foreign_plugin_imports("library", _imports_in(source, package))) is bad


def test_plugins_do_not_import_each_other() -> None:
    """Static imports only. Known gaps: importlib.import_module / __import__ with strings."""
    bad: list[str] = []
    for path in sorted(PLUGINS_DIR.rglob("*.py")):
        if path.parent == PLUGINS_DIR:
            continue
        own = path.relative_to(PLUGINS_DIR).parts[0]
        for module in _foreign_plugin_imports(own, _imported_modules(path)):
            bad.append(f"{path.relative_to(API_DIR)} imports {module}")
    assert not bad, bad


def test_core_imports_plugins_only_in_the_registry() -> None:
    bad = [
        str(path.relative_to(API_DIR))
        for path in sorted(CORE_DIR.rglob("*.py"))
        if path.name != "registry.py" and any(map(_touches_plugins, _imported_modules(path)))
    ]
    assert not bad, bad


def test_every_plugin_folder_is_registered_with_its_folder_name_as_id() -> None:
    folders = {p.name for p in PLUGINS_DIR.iterdir() if (p / "__init__.py").exists()}
    # `dummy` is the folder `make new-plugin` copies: a plugin that is deliberately not registered.
    assert folders - {"dummy"} == {p.id for p in PLUGINS}
    assert "dummy" in folders
    for plugin in PLUGINS:
        module = type(plugin).__module__
        assert module.split(".")[:3] == ["lifeboard", "plugins", plugin.id], (plugin.id, module)


def _api_routes() -> list[Any]:
    routes: list[Any] = []
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):  # included routers
            routes += route.effective_route_contexts()
        else:
            routes.append(route)
    return [r for r in routes if getattr(r, "path", "").startswith("/api")]


def _is_bare_dict(model: Any) -> bool:
    """dict, a Mapping, Any or object anywhere in the annotation (list[dict], dict | None, ...)."""
    if model is Any or model is object:
        return True
    origin = get_origin(model) or model
    if isinstance(origin, type) and issubclass(origin, Mapping):
        return True
    return any(_is_bare_dict(arg) for arg in get_args(model))


class _Item(BaseModel):
    id: int


@pytest.mark.parametrize(
    ("annotation", "bare"),
    [
        (dict, True),
        (Mapping[str, int], True),
        (object, True),
        (list[Mapping[str, Any]], True),
        (dict[str, int], True),
        (Any, True),
        (list[dict], True),
        (list[dict[str, Any]], True),
        (dict | None, True),
        (Optional[dict], True),  # noqa: UP045
        (list[Any], True),
        (_Item, False),
        (list[_Item], False),
        (_Item | None, False),
        (int, False),
    ],
)
def test_is_bare_dict(annotation: Any, bare: bool) -> None:
    assert _is_bare_dict(annotation) is bare


def test_every_api_route_has_a_response_model() -> None:
    routes = _api_routes()
    assert len(routes) >= 8  # the walk really sees the included routers
    missing = [
        f"{sorted(r.methods)} {r.path}"
        for r in routes
        if r.response_model is None and r.status_code != 204 and r.path not in RESPONSE_MODEL_EXEMPT
    ]
    assert not missing, missing
    bare = [
        f"{sorted(r.methods)} {r.path}"
        for r in routes
        if _is_bare_dict(r.response_model) and r.path not in RESPONSE_MODEL_EXEMPT
    ]
    assert not bare, f"use a pydantic model, not dict/Any: {bare}"


def _released() -> list[tuple[str, str, str]]:
    rows = []
    for line in RELEASED.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            revision, digest, name = line.split()
            rows.append((revision, digest, name))
    return rows


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(toml_file=str(API_DIR / "pyproject.toml")))


def test_released_migrations_are_unchanged() -> None:
    revisions = {r.revision for r in _script().walk_revisions()}
    rows = _released()
    assert rows
    for revision, digest, name in rows:
        path = API_DIR / "migrations" / "versions" / name
        assert path.exists(), f"released migration {name} is missing"
        assert revision in revisions, f"{revision} is not an alembic revision"
        actual = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        assert actual == digest, (
            f"{name} differs from its released.txt line. If the line is on main, restore the file "
            "and add a new revision; if not, delete the line and run `make release-migrations`"
        )


def test_every_migration_file_is_listed_in_released_txt() -> None:
    # A PR that adds a migration appends its line (`make release-migrations`) in the same PR.
    listed = {name for _, _, name in _released()}
    files = {p.name for p in (API_DIR / "migrations" / "versions").glob("*.py")}
    assert files <= listed, f"add to released.txt: {sorted(files - listed)}"


def test_schema_head_descends_from_every_released_revision() -> None:
    # Descendant, not equality: an unreleased revision on a branch extends the chain.
    ancestors = {r.revision for r in _script().iterate_revisions(SCHEMA_HEAD, "base")}
    assert {revision for revision, _, _ in _released()} <= ancestors


def test_network_guard_refuses_non_loopback_and_allows_loopback() -> None:
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        with socket.create_connection(server.getsockname(), timeout=2):
            pass


@pytest.mark.parametrize("host", ["192.0.2.1", "example.com"])
def test_network_guard_refuses_asyncio_connections(host: str) -> None:
    async def go() -> None:
        await asyncio.wait_for(asyncio.open_connection(host, 80), timeout=3)

    with pytest.raises((RuntimeError, OSError), match="must not use the network"):
        asyncio.run(go())


@pytest.mark.parametrize("url", ["http://192.0.2.1/", "http://example.com/"])
def test_network_guard_refuses_async_httpx(url: str) -> None:
    async def go() -> None:
        async with httpx.AsyncClient(timeout=3) as client:
            await client.get(url)

    with pytest.raises(Exception) as caught:  # may arrive wrapped in an ExceptionGroup
        asyncio.run(go())
    assert "must not use the network" in "".join(traceback.format_exception(caught.value))


def test_network_guard_allows_asyncio_loopback() -> None:
    async def go() -> bytes:
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"hi")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            reader, writer = await asyncio.open_connection("localhost", port)
            data = await reader.read(2)
            writer.close()
            return data

    assert asyncio.run(go()) == b"hi"


def test_release_write_uses_lf_newlines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = importlib.util.spec_from_file_location("release", API_DIR / "migrations" / "release.py")
    assert spec and spec.loader
    release = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(release)
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "20260101_abc123_x.py").write_text('revision = "abc123"\n', "utf-8")
    released = tmp_path / "released.txt"
    released.write_bytes(b"# header\n")
    monkeypatch.setattr(release, "RELEASED", released)
    monkeypatch.setattr(release, "VERSIONS", versions)
    assert release.cmd_line(["--write"]) == 0
    assert b"\r" not in released.read_bytes()


def test_release_write_appends_exactly_the_new_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = _release()
    versions = tmp_path / "versions"
    versions.mkdir()
    old, new = versions / "20260101_abc123_x.py", versions / "20260102_def456_y.py"
    old.write_bytes(b'revision = "abc123"\n')
    new.write_bytes(b'revision = "def456"\n')
    old_row = f"abc123 {hashlib.sha256(old.read_bytes()).hexdigest()}  {old.name}"
    new_row = f"def456 {hashlib.sha256(new.read_bytes()).hexdigest()}  {new.name}"
    released = tmp_path / "released.txt"
    released.write_bytes(f"# header\n{old_row}\n".encode())
    monkeypatch.setattr(release, "RELEASED", released)
    monkeypatch.setattr(release, "VERSIONS", versions)
    assert release.cmd_line(["--write"]) == 0
    assert released.read_bytes() == f"# header\n{old_row}\n{new_row}\n".encode()
    assert release.cmd_line(["--write"]) == 0  # nothing left to add
    assert released.read_bytes() == f"# header\n{old_row}\n{new_row}\n".encode()


def test_release_write_adds_a_newline_before_the_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = _release()
    versions = tmp_path / "versions"
    versions.mkdir()
    new = versions / "20260102_def456_y.py"
    new.write_bytes(b'revision = "def456"\n')
    row = f"def456 {hashlib.sha256(new.read_bytes()).hexdigest()}  {new.name}"
    released = tmp_path / "released.txt"
    released.write_bytes(b"# header")  # no trailing newline
    monkeypatch.setattr(release, "RELEASED", released)
    monkeypatch.setattr(release, "VERSIONS", versions)
    assert release.cmd_line(["--write"]) == 0
    assert released.read_bytes() == f"# header\n{row}\n".encode()


def test_release_main_usage_error_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    release = _release()
    assert release.main(["chek", "x"]) == 2
    assert "release.py" in capsys.readouterr().out


def test_release_check_refuses_an_unknown_ref() -> None:
    script = API_DIR / "migrations" / "release.py"
    result = subprocess.run(
        [sys.executable, str(script), "check", "no-such-ref-xyz"], capture_output=True, text=True
    )
    assert result.returncode == 2, result.stdout + result.stderr


# --- release.py `check` and `line`, with `git show` faked. ---

ROW_A = "aaa111 " + "a" * 64 + "  20260101_aaa111_a.py"
ROW_B = "bbb222 " + "b" * 64 + "  20260102_bbb222_b.py"


def _release() -> Any:
    spec = importlib.util.spec_from_file_location("release", API_DIR / "migrations" / "release.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _check(
    release: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    at_ref: str | None,
    now: str,
    seen: list[list[str]] | None = None,
) -> int:
    """`check` with released.txt = `now` here and `at_ref` at the ref (None: no such file)."""
    released = tmp_path / "released.txt"
    released.write_text(now, "utf-8")
    monkeypatch.setattr(release, "RELEASED", released)

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if seen is not None:
            seen.append(cmd)
        if cmd[1] == "show" and at_ref is None:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: path does not exist")
        return subprocess.CompletedProcess(cmd, 0, at_ref or "", "")

    monkeypatch.setattr(release.subprocess, "run", fake_run)
    return release.cmd_check("main")


@pytest.mark.parametrize(
    ("at_ref", "now", "code"),
    [
        (f"# c\n{ROW_A}\n{ROW_B}\n", f"{ROW_A}\n", 1),
        (f"{ROW_A}\n", ROW_A.replace("a" * 64, "c" * 64) + "\n", 1),
        (f"{ROW_A}\n", f"{ROW_A}\n{ROW_B}\n", 0),
        (f"{ROW_A}\n", f"# c\n{ROW_A.replace(' ', '   ')}\n", 0),
    ],
    ids=["removed", "changed", "added", "whitespace-only"],
)
def test_release_check_rows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    at_ref: str,
    now: str,
    code: int,
) -> None:
    assert _check(_release(), monkeypatch, tmp_path, at_ref, now) == code
    out = capsys.readouterr().out
    assert ("may only gain lines" in out) == (code == 1)


@pytest.mark.parametrize(
    ("wanted", "expect"),
    [
        ("bbb222", "20260102_bbb222_b.py"),
        ("20260102_bbb222_b.py", "20260102_bbb222_b.py"),
        ("VERSIONS/20260102_bbb222_b.py", "20260102_bbb222_b.py"),
        ("aaa111", "20260101_aaa111_a.py"),
        ("20260101_aaa111_a.py", "20260101_aaa111_a.py"),
        ("bb", None),
    ],
)
def test_release_line_filters_by_revision_or_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    wanted: str,
    expect: str | None,
) -> None:
    release = _release()
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "20260101_aaa111_a.py").write_bytes(b'revision = "aaa111"\n')
    (versions / "20260102_bbb222_b.py").write_bytes(b'revision = "bbb222"\n')
    released = tmp_path / "released.txt"
    released.write_text("", "utf-8")
    monkeypatch.setattr(release, "RELEASED", released)
    monkeypatch.setattr(release, "VERSIONS", versions)
    if wanted.startswith("VERSIONS/"):
        wanted = str(versions / wanted.removeprefix("VERSIONS/"))
    if expect is None:
        with pytest.raises(SystemExit, match="no migration matches"):
            release.cmd_line([wanted])
        return
    assert release.cmd_line([wanted]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert [ln.split()[2] for ln in printed] == [expect]


def test_release_check_shows_released_txt_by_its_repo_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[list[str]] = []
    assert _check(_release(), monkeypatch, tmp_path, f"{ROW_A}\n", f"{ROW_A}\n", seen) == 0
    assert ["git", "show", "main:api/migrations/released.txt"] in seen


def _git_repo(tmp_path: Path, released: str) -> Path:
    """A real repo with api/migrations/released.txt committed; returns that directory."""
    repo = tmp_path / "repo"
    migrations = repo / "api" / "migrations"
    migrations.mkdir(parents=True)
    (migrations / "released.txt").write_text(released, "utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t"}
    env |= {"GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull}
    for cmd in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", *cmd], cwd=repo, env=env, check=True)
    return migrations


@pytest.mark.parametrize("removed", [False, True])
def test_release_check_against_real_git(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    removed: bool,
) -> None:
    for var in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(var)
    release = _release()
    here = _git_repo(tmp_path, f"# c\n{ROW_A}\n{ROW_B}\n")
    monkeypatch.setattr(release, "HERE", here)
    monkeypatch.setattr(release, "RELEASED", here / "released.txt")
    if removed:
        (here / "released.txt").write_text(f"# c\n{ROW_A}\n", "utf-8")
    assert release.cmd_check("HEAD") == (1 if removed else 0)
    out = capsys.readouterr().out
    if removed:
        assert " ".join(ROW_B.split()) in out
    else:
        assert "keeps every row from HEAD" in out


def test_release_check_without_released_txt_at_ref_has_nothing_to_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _check(_release(), monkeypatch, tmp_path, None, f"{ROW_A}\n") == 0
    assert "nothing to check" in capsys.readouterr().out


def test_release_line_skips_listed_files_and_hashes_crlf_like_lf(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    release = _release()
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "20260101_aaa111_a.py").write_bytes(b'revision = "aaa111"\nx = 1\n')
    (versions / "20260102_bbb222_b.py").write_bytes(b'revision = "bbb222"\r\nx = 1\r\n')
    (versions / "20260103_ccc333_c.py").write_bytes(b'revision = "ccc333"\nx = 1\n')
    released = tmp_path / "released.txt"
    released.write_text(release.line_for(versions / "20260103_ccc333_c.py") + "\n", "utf-8")
    monkeypatch.setattr(release, "RELEASED", released)
    monkeypatch.setattr(release, "VERSIONS", versions)
    assert release.cmd_line([]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert [ln.split()[2] for ln in printed] == ["20260101_aaa111_a.py", "20260102_bbb222_b.py"]
    lf = tmp_path / "lf.py"
    lf.write_bytes(b'revision = "bbb222"\nx = 1\n')
    assert printed[1].split()[1] == release.line_for(lf).split()[1]


def test_release_line_reports_a_listed_migration_that_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Skipping it silently would leave a stale hash that only fails later, in the gate."""
    release = _release()
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "20260101_abc123_x.py").write_bytes(b'revision = "abc123"\n')
    released = tmp_path / "released.txt"
    released.write_bytes(b"# header\n")
    monkeypatch.setattr(release, "RELEASED", released)
    monkeypatch.setattr(release, "VERSIONS", versions)
    assert release.cmd_line(["--write"]) == 0
    assert release.cmd_line(["--write"]) == 0
    before = released.read_bytes()
    (versions / "20260101_abc123_x.py").write_bytes(b'revision = "abc123"\n# edited\n')
    capsys.readouterr()
    assert release.cmd_line(["--write"]) == 1
    assert "20260101_abc123_x.py" in capsys.readouterr().err
    assert released.read_bytes() == before


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize(
    ("event", "ref", "before_is_head", "uses_before"),
    [
        ("push", "refs/heads/main", True, True),
        ("push", "refs/heads/main", False, False),
        # A branch may still correct its own migration: only rows on main are immutable.
        ("push", "refs/heads/m9-x", True, False),
        ("pull_request", "refs/pull/1/merge", True, False),
    ],
)
def test_ci_compares_released_txt_with_the_right_base(
    event: str, ref: str, before_is_head: bool, uses_before: bool
) -> None:
    ci = (API_DIR.parent / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    step = ci.split("- name: released.txt only gains lines\n", 1)[1].split("      - name:", 1)[0]
    script = textwrap.dedent(step.split("run: |\n", 1)[1])
    assert "${{" not in script, "pass GitHub values through env so this test sees them"
    git = ["git", "rev-parse", "HEAD"]
    head = subprocess.run(git, cwd=API_DIR, capture_output=True, text=True, check=True)
    before = head.stdout.strip() if before_is_head else "0" * 40
    result = subprocess.run(
        [shutil.which("bash") or "bash", "-ec", 'uv() { echo "$@"; }\n' + script],
        cwd=API_DIR.parent,
        capture_output=True,
        text=True,
        env={**os.environ, "EVENT": event, "REF": ref, "BEFORE": before},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[-1] == (before if uses_before else "origin/main")
