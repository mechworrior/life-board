"""`make up/down/logs` refuse unless run from the directory that owns the live compose stack.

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

    def make(
        self, cwd: Path, target: str, live: list[str] | None = None, *extra: str
    ) -> subprocess.CompletedProcess[str]:
        """`live`: the working dirs the stubbed `docker ps` reports (None = no containers)."""
        if live is None:
            live_cmd = "true"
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
            env={**os.environ, "GIT_CEILING_DIRECTORIES": str(cwd.parent.parent)},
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
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def _live(tree: dict[str, Path]) -> Path:
    return tree["main"] / "deploy" / "docker"


def _assert_runs(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr
    assert "STUB" in result.stdout


def _assert_refused(result: subprocess.CompletedProcess[str]) -> None:
    out = result.stdout + result.stderr
    assert result.returncode != 0
    assert "CONFIRM_LIVE=1" in out
    assert "live data" in out
    assert "STUB" not in result.stdout


@pytest.mark.parametrize("target", TARGETS)
def test_live_dir_runs(tree: dict[str, Path], run: Run, target: str) -> None:
    _assert_runs(run.make(tree["main"], target, [str(_live(tree))]))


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
def test_live_dir_spelling_is_normalised(tree: dict[str, Path], run: Run, form) -> None:
    _assert_runs(run.make(tree["main"], "down", [form(_live(tree))]))


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("where", ["copy", "nested", "linked"])
def test_other_checkout_refuses(tree: dict[str, Path], run: Run, where: str, target: str) -> None:
    result = run.make(tree[where], target, [str(_live(tree))])
    _assert_refused(result)
    assert not run.pin.exists()
    assert not (tree[where] / "deploy/docker/.env.dev-secrets").exists()


@pytest.mark.parametrize("target", TARGETS)
def test_confirm_live_overrides(tree: dict[str, Path], run: Run, target: str) -> None:
    result = run.make(tree["copy"], target, [str(_live(tree))], "CONFIRM_LIVE=1")
    _assert_runs(result)
    assert not run.pin.exists()


def test_confirm_live_needs_1(tree: dict[str, Path], run: Run) -> None:
    _assert_refused(run.make(tree["copy"], "down", [str(_live(tree))], "CONFIRM_LIVE=0"))


@pytest.mark.parametrize("target", TARGETS)
def test_other_project_is_isolated(tree: dict[str, Path], run: Run, target: str) -> None:
    result = run.make(tree["copy"], target, [str(_live(tree))], "COMPOSE_PROJECT_NAME=lbtest")
    _assert_runs(result)
    assert "STUB -p lbtest " in result.stdout
    assert not run.pin.exists()


def test_default_project_is_lifeboard(tree: dict[str, Path], run: Run) -> None:
    result = run.make(tree["main"], "down", [str(_live(tree))])
    assert "STUB -p lifeboard " in result.stdout


@pytest.mark.parametrize("target", TARGETS)
def test_pin_used_when_no_containers(tree: dict[str, Path], run: Run, target: str) -> None:
    run.pin.parent.mkdir()
    run.pin.write_text(f"{_live(tree)}\n")
    _assert_refused(run.make(tree["copy"], target))
    _assert_runs(run.make(tree["main"], target))


def test_no_live_stack_up_writes_pin(tree: dict[str, Path], run: Run) -> None:
    _assert_runs(run.make(tree["main"], "up"))
    assert _norm(run.pin.read_text()) == _norm(str(_live(tree)))
    # The pin now protects the stack even with no containers.
    _assert_refused(run.make(tree["copy"], "down"))


def test_failed_up_writes_no_pin(tree: dict[str, Path], run: Run) -> None:
    result = run.make(tree["main"], "up", None, "COMPOSE=false")
    assert result.returncode != 0
    assert not run.pin.exists()


def test_two_live_dirs_refuse(tree: dict[str, Path], run: Run) -> None:
    other = tree["copy"] / "deploy" / "docker"
    _assert_refused(run.make(tree["main"], "down", [str(_live(tree)), str(other)]))


def test_other_targets_skip_lookup(tree: dict[str, Path], run: Run) -> None:
    result = run.make(tree["copy"], "help", [str(_live(tree))])
    assert result.returncode == 0


def test_unrelated_project_env_var_does_not_unguard(
    tree: dict[str, Path], run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECT", "lbtest")
    _assert_refused(run.make(tree["copy"], "down", [str(_live(tree))]))
