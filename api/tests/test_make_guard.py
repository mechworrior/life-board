"""`make up/down/logs` fail closed: they run only from the pinned live checkout.

Every call stubs compose (COMPOSE), the live-stack lookup (LIVE_DIRS_CMD) and the pin file
(LIVE_PIN) on the make command line, so no test can reach the real `lifeboard` project.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ["up", "down", "logs"]
UNREACHABLE = "unreachable"

pytestmark = pytest.mark.skipif(
    shutil.which("make") is None or shutil.which("git") is None, reason="needs make and git"
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _norm(path: str) -> str:
    return path.strip().replace("\\", "/").lower().rstrip("/")


def _msys(path: Path) -> str:
    """`C:\\x\\y` as Git Bash writes it: `/c/x/y`."""
    posix = path.as_posix()
    return f"/{posix[0].lower()}{posix[2:]}" if posix[1:2] == ":" else posix


class Run:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.pin = tmp / "pin" / "live-dir"

    def set_pin(self, text: str) -> None:
        self.pin.parent.mkdir(exist_ok=True)
        self.pin.write_text(f"{text}\n")

    def make(
        self,
        cwd: Path,
        target: str,
        live: list[str] | str | None = None,
        *extra: str,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """`live`: the working dirs the stubbed `docker ps` reports.

        None = no containers; UNREACHABLE = the lookup fails (docker not running).
        """
        if live is None:
            live_cmd = "true"
        elif live == UNREACHABLE:
            live_cmd = "false"
        else:
            listing = self.tmp / "live.txt"
            listing.write_text("".join(f"{line}\n" for line in live))
            live_cmd = f"cat '{listing.as_posix()}'"
        return subprocess.run(
            [
                "make",
                target,
                "COMPOSE=echo STUB",
                f"LIVE_DIRS_CMD={live_cmd}",
                f"LIVE_PIN={self.pin.as_posix()}",
                *extra,
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "GIT_CEILING_DIRECTORIES": str(cwd.parent.parent),
                **(env or {}),
            },
        )


@pytest.fixture(scope="module")
def tree(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """A main checkout M, a linked worktree, a `cp -r` copy with .git, a nested copy without."""
    base = tmp_path_factory.mktemp("guard")
    main = base / "main"
    (main / "deploy/docker").mkdir(parents=True)
    shutil.copy(ROOT / "Makefile", main / "Makefile")
    (main / "deploy/docker/.gitkeep").touch()
    _git(main, "init", "-q")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    linked = base / "linked"
    _git(main, "worktree", "add", "-q", str(linked), "-b", "wt")
    copy = base / "copy"
    shutil.copytree(main, copy)
    nested = main / "nested"
    (nested / "deploy/docker").mkdir(parents=True)
    shutil.copy(ROOT / "Makefile", nested / "Makefile")
    assert (copy / ".git").is_dir() and not (nested / ".git").exists()
    return {"main": main, "linked": linked, "copy": copy, "nested": nested}


@pytest.fixture
def run(tree: dict[str, Path], tmp_path: Path):
    yield Run(tmp_path)
    # A confirmed `up` generates secrets; drop them so "refused before any recipe" stays checkable.
    for where in tree.values():
        (where / "deploy/docker/.env.dev-secrets").unlink(missing_ok=True)


@pytest.fixture
def pinned(tree: dict[str, Path], run: Run) -> Run:
    """The pin names the main checkout."""
    run.set_pin(str(_live(tree)))
    return run


def _live(tree: dict[str, Path]) -> Path:
    return tree["main"] / "deploy" / "docker"


def _assert_runs(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr
    assert "STUB" in result.stdout


def _assert_refused(result: subprocess.CompletedProcess[str], why: str = "") -> None:
    out = result.stdout + result.stderr
    assert result.returncode != 0
    assert "CONFIRM_LIVE=1" in out
    assert "live data" in out
    assert why in out
    assert "STUB" not in result.stdout


def _pin_is(run: Run, path: Path) -> bool:
    return run.pin.exists() and _norm(run.pin.read_text()) == _norm(str(path))


# No pin: fail closed, also with no containers (the live data is in volumes).


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("where", ["main", "copy"])
def test_no_pin_refuses(tree: dict[str, Path], run: Run, where: str, target: str) -> None:
    result = run.make(tree[where], target)
    _assert_refused(result, "make pin-live CONFIRM_LIVE=1")
    assert not run.pin.exists()
    assert not (tree[where] / "deploy/docker/.env.dev-secrets").exists()


def test_no_pin_labels_say_here_still_refuses(tree: dict[str, Path], run: Run) -> None:
    _assert_refused(run.make(tree["main"], "down", [str(_live(tree))]), "pin-live")


def test_no_pin_confirmed_up_writes_pin(tree: dict[str, Path], run: Run) -> None:
    _assert_runs(run.make(tree["main"], "up", None, "CONFIRM_LIVE=1"))
    assert _pin_is(run, _live(tree))
    # The pin now protects the stack.
    _assert_refused(run.make(tree["copy"], "down"))
    _assert_runs(run.make(tree["main"], "down"))


def test_confirmed_up_with_labels_elsewhere_writes_no_pin(tree: dict[str, Path], run: Run) -> None:
    _assert_runs(run.make(tree["copy"], "up", [str(_live(tree))], "CONFIRM_LIVE=1"))
    assert not run.pin.exists()


# Pin present.


@pytest.mark.parametrize("target", TARGETS)
def test_pinned_dir_runs(tree: dict[str, Path], pinned: Run, target: str) -> None:
    _assert_runs(pinned.make(tree["main"], target))
    _assert_runs(pinned.make(tree["main"], target, [str(_live(tree))]))


@pytest.mark.parametrize(
    "form",
    [
        lambda p: str(p).upper(),
        lambda p: p.as_posix(),
        lambda p: p.as_posix() + "/",
        _msys,
    ],
    ids=["upper", "forward", "trailing-slash", "msys"],
)
def test_spelling_is_normalised(tree: dict[str, Path], run: Run, form) -> None:
    run.set_pin(form(_live(tree)))
    _assert_runs(run.make(tree["main"], "down", [form(_live(tree))]))


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("where", ["copy", "nested", "linked"])
def test_other_checkout_refuses(
    tree: dict[str, Path], pinned: Run, where: str, target: str
) -> None:
    result = pinned.make(tree[where], target)
    _assert_refused(result, "pinned in")
    assert _pin_is(pinned, _live(tree))
    assert not (tree[where] / "deploy/docker/.env.dev-secrets").exists()


def test_labels_disagreeing_with_pin_refuse(tree: dict[str, Path], pinned: Run) -> None:
    other = tree["copy"] / "deploy" / "docker"
    _assert_refused(pinned.make(tree["main"], "down", [str(other)]), "disagrees with the pin")


def test_two_label_dirs_refuse(tree: dict[str, Path], pinned: Run) -> None:
    other = tree["copy"] / "deploy" / "docker"
    _assert_refused(pinned.make(tree["main"], "down", [str(_live(tree)), str(other)]))


@pytest.mark.parametrize("target", TARGETS)
def test_confirm_live_overrides(tree: dict[str, Path], pinned: Run, target: str) -> None:
    _assert_runs(pinned.make(tree["copy"], target, [str(_live(tree))], "CONFIRM_LIVE=1"))
    assert _pin_is(pinned, _live(tree))


def test_confirm_live_needs_1(tree: dict[str, Path], pinned: Run) -> None:
    _assert_refused(pinned.make(tree["copy"], "down", None, "CONFIRM_LIVE=0"))


# Docker unreachable: refuse, not "no containers".


@pytest.mark.parametrize("target", TARGETS)
def test_docker_unreachable_refuses(tree: dict[str, Path], pinned: Run, target: str) -> None:
    _assert_refused(pinned.make(tree["main"], target, UNREACHABLE), "is docker running")


def test_docker_unreachable_confirmed_runs(tree: dict[str, Path], pinned: Run) -> None:
    _assert_runs(pinned.make(tree["main"], "down", UNREACHABLE, "CONFIRM_LIVE=1"))


# pin-live.


def test_pin_live_needs_confirm(tree: dict[str, Path], run: Run) -> None:
    _assert_refused(run.make(tree["main"], "pin-live"))
    assert not run.pin.exists()


@pytest.mark.parametrize("live", ["none", "here"])
def test_pin_live_writes_pin(tree: dict[str, Path], run: Run, live: str) -> None:
    labels = None if live == "none" else [str(_live(tree))]
    result = run.make(tree["main"], "pin-live", labels, "CONFIRM_LIVE=1")
    assert result.returncode == 0, result.stderr
    assert _pin_is(run, _live(tree))
    _assert_runs(run.make(tree["main"], "down", labels))


def test_pin_live_refuses_while_stack_runs_elsewhere(tree: dict[str, Path], run: Run) -> None:
    result = run.make(tree["copy"], "pin-live", [str(_live(tree))], "CONFIRM_LIVE=1")
    _assert_refused(result, "does not override")
    assert not run.pin.exists()


def test_pin_live_refuses_when_docker_unreachable(tree: dict[str, Path], run: Run) -> None:
    _assert_refused(run.make(tree["main"], "pin-live", UNREACHABLE, "CONFIRM_LIVE=1"))
    assert not run.pin.exists()


# Only `up` writes the pin, and only after compose succeeds.


@pytest.mark.parametrize("target", ["down", "logs"])
def test_down_logs_never_write_pin(tree: dict[str, Path], run: Run, target: str) -> None:
    _assert_runs(run.make(tree["main"], target, None, "CONFIRM_LIVE=1"))
    assert not run.pin.exists()


def test_failed_up_writes_no_pin(tree: dict[str, Path], run: Run) -> None:
    result = run.make(tree["main"], "up", None, "CONFIRM_LIVE=1", "COMPOSE=false")
    assert result.returncode != 0
    assert not run.pin.exists()


# Project name.


@pytest.mark.parametrize("target", TARGETS)
def test_other_project_is_isolated(tree: dict[str, Path], run: Run, target: str) -> None:
    result = run.make(tree["copy"], target, [str(_live(tree))], "COMPOSE_PROJECT_NAME=lbtest")
    _assert_runs(result)
    assert "STUB -p lbtest " in result.stdout
    assert not run.pin.exists()


@pytest.mark.parametrize(
    "name", ["lifeboard ", " lifeboard", "LifeBoard", "life.board", "\tlifeboard"]
)
@pytest.mark.parametrize("via", ["arg", "env"])
def test_lifeboard_spellings_are_guarded(
    tree: dict[str, Path], pinned: Run, name: str, via: str
) -> None:
    if via == "arg":
        result = pinned.make(tree["copy"], "down", None, f"COMPOSE_PROJECT_NAME={name}")
    else:
        result = pinned.make(tree["copy"], "down", env={"COMPOSE_PROJECT_NAME": name})
    _assert_refused(result)


def test_project_is_stripped_for_compose(tree: dict[str, Path], pinned: Run) -> None:
    result = pinned.make(tree["main"], "down", env={"COMPOSE_PROJECT_NAME": "\tlifeboard "})
    assert "STUB -p lifeboard -f" in result.stdout


def test_default_project_is_lifeboard(tree: dict[str, Path], pinned: Run) -> None:
    assert "STUB -p lifeboard " in pinned.make(tree["main"], "down").stdout


def test_unrelated_project_env_var_does_not_unguard(
    tree: dict[str, Path], pinned: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECT", "lbtest")
    _assert_refused(pinned.make(tree["copy"], "down"))


def test_other_targets_skip_lookup(tree: dict[str, Path], run: Run) -> None:
    assert run.make(tree["copy"], "help", UNREACHABLE).returncode == 0


REAL_PIN = Path.home() / ".config" / "lifeboard" / "live-dir"


@pytest.mark.skipif(REAL_PIN.exists(), reason="a real pin exists; never run near it")
@pytest.mark.parametrize("target", ["down", "logs"])
def test_stubbed_compose_needs_scratch_pin(tree: dict[str, Path], target: str) -> None:
    """A stubbed COMPOSE with the default LIVE_PIN would read or write Tony's real pin."""
    result = subprocess.run(
        ["make", target, "COMPOSE=echo STUB", "LIVE_DIRS_CMD=true"],
        cwd=tree["main"],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "stubbing COMPOSE needs LIVE_PIN=<scratch file>" in result.stderr
    assert "STUB" not in result.stdout
    assert not REAL_PIN.exists()
