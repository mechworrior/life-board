"""`make up/down/logs` act on the live compose project, so they refuse outside the main checkout."""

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


def _make(cwd: Path, target: str, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["make", target, "COMPOSE=echo STUB", *extra],
        cwd=cwd,
        capture_output=True,
        text=True,
        env={**os.environ, "GIT_CEILING_DIRECTORIES": str(cwd.parent)},
    )


@pytest.fixture(scope="module")
def repos(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A main checkout holding a copy of the Makefile, and a linked worktree of it."""
    main = tmp_path_factory.mktemp("main")
    shutil.copy(ROOT / "Makefile", main / "Makefile")
    (main / "deploy/docker").mkdir(parents=True)  # where `up` writes its dev secrets
    (main / "deploy/docker/.gitkeep").touch()
    _git(main, "init", "-q")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    linked = main.parent / "linked"
    _git(main, "worktree", "add", "-q", str(linked), "-b", "wt")
    return main, linked


@pytest.mark.parametrize("target", TARGETS)
def test_linked_worktree_refuses(repos: tuple[Path, Path], target: str) -> None:
    result = _make(repos[1], target)
    assert result.returncode != 0
    assert "CONFIRM_LIVE=1" in result.stdout + result.stderr
    assert "live data" in result.stdout + result.stderr
    assert "STUB" not in result.stdout
    assert not (repos[1] / "deploy/docker/.env.dev-secrets").exists()


@pytest.mark.parametrize("target", TARGETS)
def test_confirm_live_overrides(repos: tuple[Path, Path], target: str) -> None:
    result = _make(repos[1], target, "CONFIRM_LIVE=1")
    assert "STUB" in result.stdout
    assert "refusing" not in result.stderr


@pytest.mark.parametrize("target", TARGETS)
def test_main_checkout_runs(repos: tuple[Path, Path], target: str) -> None:
    result = _make(repos[0], target)
    assert result.returncode == 0
    assert "STUB" in result.stdout


@pytest.mark.parametrize("target", TARGETS)
def test_copy_without_git_refuses(tmp_path: Path, target: str) -> None:
    shutil.copy(ROOT / "Makefile", tmp_path / "Makefile")
    result = _make(tmp_path, target)
    assert result.returncode != 0
    assert "CONFIRM_LIVE=1" in result.stderr
    assert "STUB" not in result.stdout
