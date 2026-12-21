"""`make new-plugin`: scaffolds into a temp tree; pnpm and Biome are stubbed, so no network."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from lifeboard.core.registry import PLUGINS, RESERVED_IDS

ROOT = Path(__file__).resolve().parents[2]
SERVER_REGISTRY = "api/lifeboard/core/registry.py"
WEB_REGISTRY = "web/shell/src/registry.ts"
# What the repo registers today; the dummy template is a plugin folder that is not among them.
REGISTERED = [plugin.id for plugin in PLUGINS]


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("new_plugin", ROOT / "scripts/new_plugin.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


new_plugin = _load()


def _make_tree(root: Path) -> Path:
    """The parts of the repo the scaffold reads and writes, plus junk it must not copy.

    The registries are the real ones, listing the real plugins and not the dummy template, which
    is what the scaffold has to cope with.
    """
    junk = shutil.ignore_patterns("node_modules", "__pycache__", "static")
    shutil.copytree(ROOT / "api/lifeboard", root / "api/lifeboard", ignore=junk)
    shutil.copy(ROOT / "api/pyproject.toml", root / "api")
    shutil.copytree(ROOT / "web/plugins/dummy", root / "web/plugins/dummy", ignore=junk)
    (root / WEB_REGISTRY).parent.mkdir(parents=True)
    for registry in (SERVER_REGISTRY, WEB_REGISTRY):
        text = (ROOT / registry).read_text("utf-8")
        assert not re.search(r"\bdummy\b", text), f"{registry} must not register the template"
        (root / registry).write_text(text, "utf-8", newline="\n")
    for where in ("web/plugins/dummy/node_modules/x", "api/lifeboard/plugins/dummy/__pycache__"):
        (root / where).mkdir(parents=True)
        (root / where / "junk.bin").write_bytes(b"\xff")
    return root


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return _make_tree(tmp_path / "repo")


@pytest.fixture(scope="module")
def untouched(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One tree for every refusal: each test checks that nothing in it changed."""
    return _make_tree(tmp_path_factory.mktemp("refused") / "repo")


def _files(root: Path) -> dict[str, bytes]:
    """Every file but the caches that running python and ruff leaves behind."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and not {"__pycache__", ".ruff_cache"} & set(p.relative_to(root).parts)
    }


class Runner:
    """Runs the ruff steps and records the pnpm ones; `fail` names a step that raises `error`."""

    def __init__(self, fail: str = "", error: BaseException | None = None) -> None:
        self.fail = fail
        self.error = error
        self.pnpm: list[tuple[list[str], str]] = []

    def __call__(self, command: list[str], cwd: Path) -> None:
        if self.fail and self.fail in command:
            raise self.error or subprocess.CalledProcessError(1, command)
        if command[0] == "pnpm":
            self.pnpm.append((command[1:], cwd.name))
        else:
            subprocess.run(command, cwd=cwd, check=True)


def _scaffold(root: Path, id: str, name: str = "", run: Any = None) -> int:
    env = {"NEW_PLUGIN_ID": id, "NEW_PLUGIN_NAME": name}
    return new_plugin.main(env, root, run or Runner())


PROBE = """
import asyncio, email.message, json
import lifeboard
from lifeboard.core.registry import PLUGINS
from lifeboard.main import create_app
app = create_app()  # validates the registry and the tables
assert "site-packages" not in email.message.__file__ and "lifeboard" not in email.__file__
summary = asyncio.run(PLUGINS[-1].summary(None, None))
print(json.dumps({
    "file": lifeboard.__file__,
    "plugins": {p.id: p.name for p in PLUGINS},
    "paths": list(app.openapi()["paths"]),
    "schemas": list(app.openapi()["components"]["schemas"]),
    "attention": [a.id for a in summary.attention],
}))
"""


def _probe(root: Path) -> dict[str, Any]:
    """Import the scaffolded api in a fresh interpreter."""
    done = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=root / "api",
        env={**os.environ, "PYTHONPATH": str(root / "api"), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _lint(root: Path) -> None:
    for check in (["check"], ["format", "--check"]):
        subprocess.run([sys.executable, "-m", "ruff", *check, "."], cwd=root / "api", check=True)


# The second name is as long as allowed, with characters that mean something to a shell or JSX.
@pytest.mark.parametrize(
    ("id", "name", "shown"),
    [("demo", "", "Demo"), ("email", "Tony's R&D 本棚 number 12345678901234567", None)],
)
def test_scaffold(tree: Path, id: str, name: str, shown: str | None) -> None:
    before = _files(tree)
    runner = Runner()
    assert _scaffold(tree, id, name, runner) == 0
    after = _files(tree)
    shown = shown or name

    # Only the two folders are new, only the two registries changed, and no junk was copied.
    added = after.keys() - before.keys()
    assert {p.replace(f"/plugins/{id}/", "/plugins/dummy/") for p in added} == {
        p for p in before if "/plugins/dummy/" in p and "junk.bin" not in p
    }
    changed = {p for p in before if after[p] != before[p]}
    assert changed == {SERVER_REGISTRY, WEB_REGISTRY}
    for path in added:
        assert b"dummy" not in after[path].lower(), path
        assert b"\r" not in after[path], path

    server = (tree / f"api/lifeboard/plugins/{id}/__init__.py").read_text("utf-8")
    assert f'    name = "{shown}"\n' in server
    _lint(tree)

    # Web: package, id, route, heading, registry.
    web = tree / "web/plugins" / id
    assert (
        json.loads((web / "package.json").read_text("utf-8"))["name"] == f"@lifeboard/plugin-{id}"
    )
    assert f'id: "{id}"' in (web / "src/index.ts").read_text("utf-8")
    hook = (web / "src/useHello.ts").read_text("utf-8")
    assert f'.GET("/api/{id}/hello")' in hook
    # The template's local type and its comment do not apply to a registered plugin.
    assert "as unknown" not in hook and "scaffold template" not in hook
    assert f">{shown}</h2>" in (web / "src/Page.tsx").read_text("utf-8")
    registry = (tree / WEB_REGISTRY).read_text("utf-8")
    assert f'import {id} from "@lifeboard/plugin-{id}";\n' in registry
    assert _web_ids(registry) == [*REGISTERED, id]
    assert re.findall(
        r"^    (\w+)\.plugin,$", (tree / SERVER_REGISTRY).read_text("utf-8"), re.M
    ) == [
        *REGISTERED,
        id,
    ]

    # The lockfile is updated even where CI=1 would freeze it, then Biome sorts the web side.
    assert runner.pnpm == [
        (["install", "--no-frozen-lockfile"], "web"),
        (["exec", "biome", "check", "--write", f"plugins/{id}", "shell/src/registry.ts"], "web"),
    ]


def _web_ids(registry: str) -> list[str]:
    """The names in `export const plugins: WebPlugin[] = [...]`, in order."""
    match = re.search(r"= \[(.*?)\];", registry, re.S)
    assert match
    return [name for name in re.split(r"[\s,]+", match[1]) if name]


def test_the_template_is_not_registered_in_the_repo() -> None:
    assert (ROOT / "api/lifeboard/plugins/dummy/__init__.py").is_file()
    assert (ROOT / "web/plugins/dummy/package.json").is_file()
    assert "dummy" not in REGISTERED
    assert "dummy" not in _web_ids((ROOT / WEB_REGISTRY).read_text("utf-8"))


def test_the_scaffolded_api_imports_and_validates(tree: Path) -> None:
    """Also with an id that is a stdlib module: `import email` still finds the stdlib one."""
    assert _scaffold(tree, "demo", "Demo log") == 0
    assert _scaffold(tree, "email") == 0
    api = _probe(tree)
    assert Path(api["file"]).is_relative_to(tree)
    # The new plugins are registered after the real ones, and the template still is not.
    assert list(api["plugins"]) == [*REGISTERED, "demo", "email"]
    assert api["plugins"]["demo"] == "Demo log" and api["plugins"]["email"] == "Email"
    assert {"/api/demo/hello", "/api/email/hello"} <= set(api["paths"])
    assert "/api/dummy/hello" not in api["paths"]
    assert {"DemoHello", "EmailHello"} <= set(api["schemas"])
    assert "DummyHello" not in api["schemas"]
    assert not [s for s in api["schemas"] if s.startswith("lifeboard__")]  # no name clash
    assert api["attention"] == ["email-ping", "email-settings"]


def test_longest_ids_and_wrapped_registries(tree: Path) -> None:
    """Enough long ids that ruff (and Biome, imitated here) wraps the registry lines."""
    ids = [letter * new_plugin.MAX_ID for letter in "cabd"]
    for id in ids:
        assert _scaffold(tree, id, "N" * new_plugin.MAX_NAME) == 0
    assert "import (\n" in (tree / SERVER_REGISTRY).read_text("utf-8")
    path = tree / WEB_REGISTRY
    text = path.read_text("utf-8")
    path.write_text(re.sub(r"= \[(.*)\];", r"= [\n  \1,\n];", text), "utf-8", newline="\n")
    assert _scaffold(tree, "walking") == 0
    _lint(tree)
    assert "d, walking,\n];" in path.read_text("utf-8")
    plugins = re.findall(r"^    (\w+)\.plugin,$", (tree / SERVER_REGISTRY).read_text("utf-8"), re.M)
    assert plugins == [*REGISTERED, *ids, "walking"]


@pytest.mark.parametrize(
    ("id", "why"),
    [
        ("", "missing id"),
        *((bad, "must be a lowercase letter") for bad in (
            "Demo", "1demo", "de-mo", "de_mo", "de mo", "../demo", "demo\n", "démo", "demo;ls",
            "$(touch x)", "a" * 21,
        )),
        *((id, "reserved for the core") for id in sorted(RESERVED_IDS - {"sqlite"})),
        ("class", "Python keyword"),
        ("match", "Python keyword"),
        ("filter", "Python builtin"),
        ("re", "standard library"),
        ("calendar", "standard library"),
        ("new", "JavaScript"),
        ("undefined", "JavaScript"),
        ("let", "JavaScript"),
        ("constructor", "JavaScript"),
        *((id, "loop variable") for id in ("field", "name", "plugin", "tool")),
        ("data", "gitignore"),
        ("con", "Windows"),
        ("com1", "Windows"),
        ("dummy", "already exists"),
    ],
)  # fmt: skip
def test_bad_id_is_refused_before_writing(
    untouched: Path, capsys: pytest.CaptureFixture[str], id: str, why: str
) -> None:
    _refused(untouched, capsys, id, "", why)


def _refused(tree: Path, capsys: pytest.CaptureFixture[str], id: str, name: str, why: str) -> None:
    before = _files(tree)
    runner = Runner()
    assert _scaffold(tree, id, name, runner) == 2
    err = capsys.readouterr().err
    assert why in err and "Nothing was written" in err
    assert _files(tree) == before
    assert runner.pnpm == []


@pytest.mark.parametrize(
    "name",
    [
        'a"b',
        "a\\b",
        "<b>",
        "{x}",
        "a&lt;b",
        "a\nb",
        "/tmp",
        "-x",
        "x" * 41,
        "a\udc80",
        "??",
        "x // y",
        "a/*b*/",
    ],
)
def test_bad_name_is_refused_before_writing(
    untouched: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    _refused(untouched, capsys, "demo", name, "name")


@pytest.mark.parametrize("folder", ["api/lifeboard/plugins/demo", "web/plugins/demo"])
def test_a_folder_on_either_side_is_refused(
    tree: Path, capsys: pytest.CaptureFixture[str], folder: str
) -> None:
    (tree / folder).mkdir(parents=True)
    _refused(tree, capsys, "demo", "", f"{folder} already exists")


@pytest.mark.parametrize(
    ("registry", "line"),
    [(SERVER_REGISTRY, "# demo.plugin\n"), (WEB_REGISTRY, '// "@lifeboard/plugin-demo"\n')],
)
def test_an_id_left_in_a_registry_is_refused(
    tree: Path, capsys: pytest.CaptureFixture[str], registry: str, line: str
) -> None:
    (tree / registry).write_text(line + (tree / registry).read_text("utf-8"), "utf-8")
    _refused(tree, capsys, "demo", "", f"{registry} already lists 'demo'")


def test_an_unrecognised_registry_is_refused(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tree / WEB_REGISTRY).write_text("export const plugins = {};\n", "utf-8")
    _refused(tree, capsys, "demo", "", "does not look as expected")


def test_the_real_registries_are_recognised() -> None:
    changed = new_plugin.registrations(ROOT, "zzz")
    assert "    zzz.plugin,\n]\n" in changed[SERVER_REGISTRY]
    assert re.search(r"\w, zzz,?\s*\];", changed[WEB_REGISTRY])


def test_ignored_folder_names_match_gitignore() -> None:
    ignored = re.findall(r"^([a-z][a-z0-9]*)/$", (ROOT / ".gitignore").read_text("utf-8"), re.M)
    assert set(ignored) == new_plugin.IGNORED_DIRS


@pytest.mark.parametrize("step", ["format", "install", "biome"])
def test_a_failed_step_says_what_was_written_and_how_to_undo_it(
    tree: Path, capsys: pytest.CaptureFixture[str], step: str
) -> None:
    before = _files(tree)
    assert _scaffold(tree, "demo", run=Runner(fail=step)) == 1
    err = capsys.readouterr().err
    after = _files(tree)
    touched = {p for p in after if after[p] != before.get(p)}
    assert {p for p in touched if f"  {p}\n" not in err} == set()
    assert ("  web/pnpm-lock.yaml\n" in err) == (step != "format")
    assert "rm -rf api/lifeboard/plugins/demo web/plugins/demo\n" in err
    for registry in (SERVER_REGISTRY, WEB_REGISTRY):
        assert f"in {registry}: remove" in err
    # With CI set, a plain install would keep the stale lockfile.
    assert "cd web && pnpm install --no-frozen-lockfile " in err
    # Never a wider checkout: it would discard the user's other work.
    files = f"{SERVER_REGISTRY} {WEB_REGISTRY} web/pnpm-lock.yaml"
    assert [line for line in err.splitlines() if "git checkout" in line] == [
        f"If those files had no other changes: git checkout -- {files}"
    ]


def test_an_interrupted_scaffold_says_how_to_undo_it(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _scaffold(tree, "demo", run=Runner("install", KeyboardInterrupt())) == 1
    assert "failed: KeyboardInterrupt" in (err := capsys.readouterr().err) and "To undo:" in err


def test_a_step_that_exits_nonzero_raises(tmp_path: Path) -> None:
    new_plugin.run_step([sys.executable, "-c", ""], tmp_path)
    with pytest.raises(subprocess.CalledProcessError):
        new_plugin.run_step([sys.executable, "-c", "raise SystemExit(1)"], tmp_path)


def test_pnpm_can_be_overridden(tree: Path) -> None:
    ran: list[list[str]] = []
    env = {"NEW_PLUGIN_ID": "demo", "PNPM": "nosuchtool pnpm"}
    assert new_plugin.main(env, tree, lambda command, cwd: ran.append(command)) == 0
    assert [c[:3] for c in ran[-2:]] == [["nosuchtool", "pnpm", s] for s in ("install", "exec")]


# --- The Makefile passes id and name as data. ---

needs_make = pytest.mark.skipif(
    shutil.which("make") is None or shutil.which("sh") is None, reason="needs make and sh"
)

STUB = """
import json, os, sys
keys = ("NEW_PLUGIN_ID", "NEW_PLUGIN_NAME", "id", "name")
text = json.dumps([sys.argv[1:], *(os.environ.get(k) for k in keys)])
open(os.environ["STUB_OUT"], "w", encoding="utf-8").write(text)
"""


def _make(tmp_path: Path, *args: str, **env: str) -> list[Any]:
    """Run the real target with `uv` stubbed: what the script would receive."""
    stub, out = tmp_path / "stub.py", tmp_path / "out.json"
    stub.write_text(STUB, "utf-8")
    uv = f'"{Path(sys.executable).as_posix()}" "{stub.as_posix()}"'
    inherited = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MFLAGS", "id")}
    done = subprocess.run(
        ["make", "new-plugin", f"UV={uv}", *args],
        cwd=ROOT,
        env={**inherited, "STUB_OUT": str(out), **env},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    return json.loads(out.read_text("utf-8"))


@needs_make
@pytest.mark.parametrize(
    "template",
    ["$(shell touch {p})", "`touch {p}`", "$$(touch {p})", "x; touch {p}", '" && touch {p} "',
     "' ; touch {p} ; '", "x\ntouch {p}", "$(eval $(shell touch {p}))", "%PATH% | touch {p}"],
)  # fmt: skip
def test_make_never_runs_the_id_or_the_name(tmp_path: Path, template: str) -> None:
    pwned = tmp_path / "pwned"
    text = template.replace("{p}", pwned.as_posix())
    argv, id, name, *leaked = _make(tmp_path, f"id={text}", f"name={text}")
    assert not pwned.exists()
    assert (id, name) == (text, text)
    assert argv == ["run", "python", "../scripts/new_plugin.py"]
    assert leaked == [None, None]


@needs_make
def test_make_takes_id_and_name_only_from_the_command_line(tmp_path: Path) -> None:
    _, id, name, *_ = _make(tmp_path, "id=demo", NEW_PLUGIN_NAME="stray", name="stray")
    assert (id, name or "") == ("demo", "")
    assert _make(tmp_path, "id=demo", "name=Tony's R&D")[2] == "Tony's R&D"
