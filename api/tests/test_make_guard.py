"""`make up/down/logs` fail closed: they run only from the pinned live checkout.

The decision lives in `scripts/live_guard.py`; most cases call it directly. The make-level
tests stub compose (COMPOSE), the container lookup (LIVE_LABELS_FROM) and the pin (LIVE_PIN)
on the make command line, so no test can reach the real `lifeboard` project or pin.
"""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "live_guard.py"
TARGETS = ["up", "down", "logs"]
UNREACHABLE = "UNREACHABLE"
REAL_PINS = {
    Path(re.sub(r"^/([a-zA-Z])/", r"\1:/", base) if os.name == "nt" else base)
    / ".config/lifeboard/live-dir"
    for base in (str(Path.home()), os.environ.get("HOME"), os.environ.get("USERPROFILE"))
    if base
}


def _real_pins() -> dict[Path, bytes | None]:
    return {p: p.read_bytes() if p.exists() else None for p in REAL_PINS}


@pytest.fixture(autouse=True)
def real_pin_untouched() -> Iterator[None]:
    before = _real_pins()
    yield
    assert _real_pins() == before, "a test touched the real pin"


def _norm(path: str) -> str:
    return path.strip().replace("\\", "/").lower().rstrip("/")


def _msys(path: Path) -> str:
    """`C:\\x\\y` as Git Bash writes it: `/c/x/y`."""
    posix = path.as_posix()
    return f"/{posix[0].lower()}{posix[2:]}" if posix[1:2] == ":" else posix


def _assert_refused(result: subprocess.CompletedProcess[str], why: str = "") -> None:
    out = result.stdout + result.stderr
    assert result.returncode != 0, out
    assert "CONFIRM_LIVE=1" in out
    assert "live data" in out
    assert why in out
    assert "STUB" not in result.stdout


# --- The script. ---


class Guard:
    """`live`: the working dirs the stubbed lookup reports; None = no containers."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.pin = tmp / "pin" / "live-dir"
        self.main = tmp / "main" / "deploy" / "docker"
        self.copy = tmp / "copy" / "deploy" / "docker"
        self.nested = tmp / "main" / "nested" / "deploy" / "docker"

    def set_pin(self, text: str | Path) -> None:
        self.pin.parent.mkdir(exist_ok=True)
        self.pin.write_text(f"{text}\n")

    def labels(self, live: list[str | Path] | str | None) -> str:
        if live == UNREACHABLE:
            return UNREACHABLE
        listing = self.tmp / "labels.txt"
        listing.write_text("".join(f"{line}\n" for line in live or []))
        return str(listing)

    def run(
        self,
        cmd: str,
        here: Path | str,
        live: list[str | Path] | str | None = None,
        *extra: str,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *cmd.split(), "--here", str(here)]
            + ["--pin", str(self.pin), "--labels-from", self.labels(live), *extra],
            capture_output=True,
            text=True,
        )

    def pin_is(self, path: Path) -> bool:
        return self.pin.exists() and _norm(self.pin.read_text()) == _norm(str(path))


@pytest.fixture
def g(tmp_path: Path) -> Guard:
    return Guard(tmp_path)


@pytest.fixture
def pinned(g: Guard) -> Guard:
    """The pin names the main checkout."""
    g.set_pin(g.main)
    return g


def _ok(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr


# No pin: fail closed, also with no containers (the live data is in volumes).


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("where", ["main", "copy"])
def test_no_pin_refuses(g: Guard, where: str, target: str) -> None:
    _assert_refused(g.run(f"check {target}", getattr(g, where)), "make pin-live CONFIRM_LIVE=1")
    assert not g.pin.exists()


def test_no_pin_labels_say_here_still_refuses(g: Guard) -> None:
    _assert_refused(g.run("check down", g.main, [g.main]), "pin-live")


@pytest.mark.parametrize("target", TARGETS)
def test_confirmed_check_never_writes_pin(g: Guard, target: str) -> None:
    """S1: only `pin-live` writes the pin; a confirmed `up` from anywhere must not adopt it."""
    _ok(g.run(f"check {target}", g.main, None, "--confirm", "1"))
    assert not g.pin.exists()
    g.set_pin(g.main)
    _ok(g.run(f"check {target}", g.copy, None, "--confirm", "1"))
    assert g.pin_is(g.main)


# Pin present.


@pytest.mark.parametrize("target", TARGETS)
def test_pinned_dir_runs(pinned: Guard, target: str) -> None:
    _ok(pinned.run(f"check {target}", pinned.main))
    _ok(pinned.run(f"check {target}", pinned.main, [pinned.main]))


@pytest.mark.parametrize(
    "form",
    [
        lambda p: str(p).upper(),
        lambda p: p.as_posix(),
        lambda p: p.as_posix() + "/",
        lambda p: str(p) + "\\",
        _msys,
    ],
    ids=["upper", "forward", "trailing-slash", "trailing-backslash", "msys"],
)
def test_spelling_is_normalised(g: Guard, form) -> None:
    g.set_pin(form(g.main))
    _ok(g.run("check down", g.main, [form(g.main)]))
    _ok(g.run("check down", form(g.main), [g.main]))


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("where", ["copy", "nested"])
def test_other_checkout_refuses(pinned: Guard, where: str, target: str) -> None:
    _assert_refused(pinned.run(f"check {target}", getattr(pinned, where)), "pinned in")
    assert pinned.pin_is(pinned.main)


def test_messages_keep_paths_as_written(g: Guard) -> None:
    g.set_pin("C:/Live/Deploy/Docker")
    result = g.run("check down", "D:/Copy/Deploy/Docker")
    _assert_refused(result, "it runs from C:/Live/Deploy/Docker (pinned in")
    assert "not D:/Copy/Deploy/Docker" in result.stderr


def test_labels_disagreeing_with_pin_refuse(pinned: Guard) -> None:
    result = pinned.run("check down", pinned.main, [pinned.copy])
    _assert_refused(result, "disagrees with the pin")
    assert str(pinned.copy) in result.stderr


def test_two_label_dirs_refuse(pinned: Guard) -> None:
    _assert_refused(pinned.run("check down", pinned.main, [pinned.main, pinned.copy]))


def test_pin_with_two_dirs_refuses(g: Guard) -> None:
    g.set_pin(f"{g.main}\n{g.copy}")
    _assert_refused(g.run("check down", g.main))


@pytest.mark.parametrize("target", TARGETS)
def test_confirm_live_overrides(pinned: Guard, target: str) -> None:
    _ok(pinned.run(f"check {target}", pinned.copy, [pinned.main], "--confirm", "1"))
    assert pinned.pin_is(pinned.main)


@pytest.mark.parametrize("value", ["0", "", " 1", "1 ", "yes", "true", "11"])
def test_confirm_live_needs_exactly_1(pinned: Guard, value: str) -> None:
    _assert_refused(pinned.run("check down", pinned.copy, None, "--confirm", value))


# Docker unreachable: refuse, not "no containers".


@pytest.mark.parametrize("target", TARGETS)
def test_docker_unreachable_refuses(pinned: Guard, target: str) -> None:
    result = pinned.run(f"check {target}", pinned.main, UNREACHABLE)
    _assert_refused(result, "is docker running")


def test_missing_labels_file_is_unreachable(pinned: Guard) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "check", "down", "--here", str(pinned.main)]
        + ["--pin", str(pinned.pin), "--labels-from", str(pinned.tmp / "absent.txt")],
        capture_output=True,
        text=True,
    )
    _assert_refused(result, "is docker running")


def test_docker_unreachable_confirmed_runs(pinned: Guard) -> None:
    _ok(pinned.run("check down", pinned.main, UNREACHABLE, "--confirm", "1"))


def _load_guard():
    spec = importlib.util.spec_from_file_location("live_guard", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "cmd",
    [[sys.executable, "-c", "import sys; sys.exit(1)"], ["lifeboard-no-such-docker-binary"]],
    ids=["docker-fails", "docker-missing"],
)
def test_real_lookup_failure_is_unreachable(
    cmd: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    guard = _load_guard()
    monkeypatch.setattr(guard, "DOCKER_PS", cmd)
    assert guard.read_labels(None) is None


def test_real_lookup_reads_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = _load_guard()
    monkeypatch.setattr(guard, "DOCKER_PS", [sys.executable, "-c", "print('/a\\n\\n/b\\n/a')"])
    assert guard.read_labels(None) == ["/a", "/b"]


# pin.


def test_pin_needs_confirm(g: Guard) -> None:
    _assert_refused(g.run("pin", g.main))
    _assert_refused(g.run("pin", g.main, None, "--confirm", "yes"))
    assert not g.pin.exists()


@pytest.mark.parametrize("live", ["none", "here"])
def test_pin_writes_pin(g: Guard, live: str) -> None:
    labels = None if live == "none" else [g.main]
    result = g.run("pin", g.main, labels, "--confirm", "1")
    _ok(result)
    assert f"pinned {g.main} in {g.pin}" in result.stdout
    assert g.pin.read_text() == f"{g.main}\n"
    _ok(g.run("check down", g.main, labels))


def test_pin_refuses_while_stack_runs_elsewhere(g: Guard) -> None:
    _assert_refused(g.run("pin", g.copy, [g.main], "--confirm", "1"), "does not override")
    assert not g.pin.exists()


def test_pin_refuses_when_docker_unreachable(g: Guard) -> None:
    result = g.run("pin", g.main, UNREACHABLE, "--confirm", "1")
    _assert_refused(result, "is docker running")
    assert not g.pin.exists()


# Project name.


@pytest.mark.parametrize("target", TARGETS)
def test_other_project_is_isolated(g: Guard, target: str) -> None:
    _ok(g.run(f"check {target}", g.copy, UNREACHABLE, "--project", "lbtest"))


@pytest.mark.parametrize(
    "name", ["", "lifeboard", "lifeboard ", " lifeboard", "LifeBoard", "life.board", "\tlifeboard"]
)
def test_lifeboard_spellings_are_guarded(pinned: Guard, name: str) -> None:
    _assert_refused(pinned.run("check down", pinned.copy, None, f"--project={name}"))


# Stubbed compose with the default pin: refuse before reading anything.


@pytest.mark.parametrize("cmd", ["check down", "check up", "pin"])
def test_stubbed_with_default_pin_refuses(pinned: Guard, cmd: str) -> None:
    """Even for another project, confirmed: refused before the pin or labels are read."""
    project = ["--project", "lbtest"] if cmd.startswith("check") else []
    flags = ["--confirm", "1", *project, "--stubbed", "--default-pin"]
    result = pinned.run(cmd, pinned.main, None, *flags)
    assert result.returncode != 0
    assert "stubbing COMPOSE needs LIVE_PIN=<scratch file>" in result.stderr
    assert pinned.pin_is(pinned.main)


# --- Through make. ---


MAKE = shutil.which("make")
needs_make = pytest.mark.skipif(MAKE is None, reason="needs make")
# An allowed `up` and `help` run POSIX recipes; without `sh` native make uses cmd.exe.
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh (Git Bash)")


class Make:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.pin = tmp / "pin" / "live-dir"

    def set_pin(self, path: Path) -> None:
        self.pin.parent.mkdir(exist_ok=True)
        self.pin.write_text(f"{path}\n")

    def __call__(
        self,
        cwd: Path,
        target: str,
        live: list[Path] | str | None = None,
        *extra: str,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if live == UNREACHABLE:
            labels = UNREACHABLE
        else:
            listing = self.tmp / "labels.txt"
            listing.write_text("".join(f"{line}\n" for line in live or []))
            labels = listing.as_posix()
        return subprocess.run(
            [MAKE or "make", target, "COMPOSE=echo STUB", f"LIVE_PIN={self.pin.as_posix()}"]
            + [f"LIVE_LABELS_FROM={labels}", *extra],
            cwd=cwd,
            capture_output=True,
            text=True,
            env={**os.environ, **(env or {})},
        )


@pytest.fixture(scope="module")
def tree(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """A main checkout, a `cp -r` copy, and a nested copy, each with the Makefile and script."""
    base = tmp_path_factory.mktemp("guard")
    main = base / "main"
    nested = main / "nested"
    for where in (main, nested):
        (where / "deploy/docker").mkdir(parents=True)
        (where / "scripts").mkdir()
        shutil.copy(ROOT / "Makefile", where / "Makefile")
        shutil.copy(SCRIPT, where / "scripts" / "live_guard.py")
    copy = base / "copy"
    shutil.copytree(main, copy, ignore=shutil.ignore_patterns("nested"))
    return {"main": main, "copy": copy, "nested": nested}


def _live(tree: dict[str, Path]) -> Path:
    return tree["main"] / "deploy" / "docker"


@pytest.fixture
def make(tree: dict[str, Path], tmp_path: Path) -> Iterator[Make]:
    yield Make(tmp_path)
    # An allowed `up` generates secrets; drop them so "refused before any recipe" stays checkable.
    for where in tree.values():
        (where / "deploy/docker/.env.dev-secrets").unlink(missing_ok=True)


@pytest.fixture
def mpinned(tree: dict[str, Path], make: Make) -> Make:
    make.set_pin(_live(tree))
    return make


def _runs(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr
    assert "STUB" in result.stdout


@needs_make
@pytest.mark.parametrize("target", [pytest.param("up", marks=needs_sh), "down", "logs"])
def test_make_pinned_runs(tree: dict[str, Path], mpinned: Make, target: str) -> None:
    _runs(mpinned(tree["main"], target))


@needs_make
@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("where", ["copy", "nested"])
def test_make_other_checkout_refuses(
    tree: dict[str, Path], mpinned: Make, where: str, target: str
) -> None:
    _assert_refused(mpinned(tree[where], target), "pinned in")
    # Nothing ran before the guard.
    assert not (tree[where] / "deploy/docker/.env.dev-secrets").exists()


@needs_make
def test_make_no_pin_refuses(tree: dict[str, Path], make: Make) -> None:
    _assert_refused(make(tree["main"], "down"), "make pin-live CONFIRM_LIVE=1")


@needs_make
@needs_sh
def test_make_up_never_writes_pin(tree: dict[str, Path], mpinned: Make) -> None:
    """S1: a confirmed `up` from a copy, with no containers, leaves the pin on main."""
    _runs(mpinned(tree["copy"], "up", None, "CONFIRM_LIVE=1"))
    assert mpinned.pin.read_text() == f"{_live(tree)}\n"


@needs_make
@needs_sh
def test_make_confirmed_up_without_pin_writes_none(tree: dict[str, Path], make: Make) -> None:
    _runs(make(tree["main"], "up", None, "CONFIRM_LIVE=1"))
    assert not make.pin.exists()


@needs_make
def test_make_pin_live(tree: dict[str, Path], make: Make) -> None:
    _assert_refused(make(tree["main"], "pin-live"))
    assert not make.pin.exists()
    result = make(tree["main"], "pin-live", None, "CONFIRM_LIVE=1")
    assert result.returncode == 0, result.stderr
    assert _norm(make.pin.read_text()) == _norm(str(_live(tree)))
    _runs(make(tree["main"], "down"))
    _assert_refused(make(tree["copy"], "down"))


@needs_make
def test_make_pin_live_refuses_while_stack_runs_elsewhere(
    tree: dict[str, Path], make: Make
) -> None:
    result = make(tree["copy"], "pin-live", [_live(tree)], "CONFIRM_LIVE=1")
    _assert_refused(result, "does not override")
    assert not make.pin.exists()


@needs_make
def test_make_other_project_is_isolated(tree: dict[str, Path], make: Make) -> None:
    result = make(tree["copy"], "down", UNREACHABLE, "COMPOSE_PROJECT_NAME=lbtest")
    _runs(result)
    assert "STUB -p lbtest " in result.stdout


@needs_make
@pytest.mark.parametrize("via", ["arg", "env"])
def test_make_lifeboard_spelling_is_guarded(tree: dict[str, Path], mpinned: Make, via: str) -> None:
    if via == "arg":
        result = mpinned(tree["copy"], "down", None, "COMPOSE_PROJECT_NAME= LifeBoard")
    else:
        result = mpinned(tree["copy"], "down", env={"COMPOSE_PROJECT_NAME": "\tLife.Board "})
    _assert_refused(result)


@needs_make
def test_make_project_is_stripped_for_compose(tree: dict[str, Path], mpinned: Make) -> None:
    result = mpinned(tree["main"], "down", env={"COMPOSE_PROJECT_NAME": "\tlifeboard "})
    assert "STUB -p lifeboard -f" in result.stdout


@needs_make
def test_make_unrelated_project_env_var_does_not_unguard(
    tree: dict[str, Path], mpinned: Make
) -> None:
    _assert_refused(mpinned(tree["copy"], "down", env={"PROJECT": "lbtest"}))


@needs_make
@needs_sh
def test_make_other_targets_skip_guard(tree: dict[str, Path], make: Make) -> None:
    assert make(tree["copy"], "help", UNREACHABLE).returncode == 0


@needs_make
def test_make_python_missing_refuses(tree: dict[str, Path], mpinned: Make) -> None:
    result = mpinned(tree["main"], "down", None, "GUARD_PY=lifeboard-no-such-python")
    assert result.returncode != 0
    assert "STUB" not in result.stdout


@needs_make
@pytest.mark.skipif(
    any(p.exists() for p in REAL_PINS), reason="a real pin exists; never run near it"
)
@pytest.mark.parametrize("target", ["down", "logs", "pin-live"])
def test_make_stubbed_compose_needs_scratch_pin(tree: dict[str, Path], target: str) -> None:
    """A stubbed COMPOSE with the default LIVE_PIN would read or write Tony's real pin."""
    result = subprocess.run(
        [MAKE or "make", target, "COMPOSE=echo STUB", f"LIVE_LABELS_FROM={UNREACHABLE}"]
        + ["CONFIRM_LIVE=1"],
        cwd=tree["main"],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "stubbing COMPOSE needs LIVE_PIN=<scratch file>" in result.stderr
    assert "STUB" not in result.stdout


def _cmd_exe_env() -> dict[str, str]:
    """PATH with make, python and Windows only: no `sh`, so native make runs recipes in cmd.exe."""
    keep = [str(Path(MAKE or "make").parent), str(Path(sys.executable).parent)]
    windir = os.environ.get("SYSTEMROOT", r"C:\Windows")
    path = os.pathsep.join([*keep, rf"{windir}\System32", windir])
    assert shutil.which("sh", path=path) is None, path
    env = {k: v for k, v in os.environ.items() if k.upper() not in {"PATH", "SHELL", "MAKEFLAGS"}}
    return {**env, "PATH": path}


@needs_make
@pytest.mark.skipif(os.name != "nt", reason="cmd.exe is Windows only")
def test_make_under_cmd_exe(tree: dict[str, Path], make: Make) -> None:
    """B1: under cmd.exe the old `$(shell ...)` guard returned empty and let `down` through."""
    env = _cmd_exe_env()
    _assert_refused(make(tree["copy"], "down", None, env=env), "make pin-live CONFIRM_LIVE=1")
    make.set_pin(_live(tree))
    _assert_refused(make(tree["copy"], "down", None, env=env), "pinned in")
    _runs(make(tree["main"], "down", None, env=env))


@needs_make
def test_make_ignore_errors_cannot_run_past_a_refusal(tree: dict[str, Path], make: Make) -> None:
    """`make -i` ignores a failing line, so the guard shares its line with compose."""
    for target in ("down", "logs"):
        result = make(tree["copy"], target, None, "-i")
        assert "STUB" not in result.stdout, result.stdout
