"""`make up/down/logs` fail closed: they run only from the pinned live checkout.

The decision lives in `scripts/live_guard.py`; most cases call it directly. The make-level
tests stub compose (COMPOSE), the container lookup (LIVE_LABELS_FROM) and the pin (LIVE_PIN)
on the make command line, so no test can reach the real `lifeboard` project or pin.
"""

import importlib.util
import json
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
        compose: str = "echo STUB",
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *cmd.split(), "--here", str(here)]
            + ["--pin", str(self.pin), "--labels-from", self.labels(live), *extra]
            + ["--compose", compose],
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
        pytest.param(
            lambda p: str(p).upper(),
            marks=pytest.mark.skipif(os.name != "nt", reason="case matters off Windows"),
        ),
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


posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows paths ignore case")


def _case_pair(tmp: Path) -> tuple[Path, Path]:
    """Two existing dirs whose paths differ only by case."""
    lower, upper = tmp / "lb" / "deploy" / "docker", tmp / "LB" / "deploy" / "docker"
    lower.mkdir(parents=True)
    upper.mkdir(parents=True, exist_ok=True)
    if os.path.samefile(lower, upper):
        pytest.skip("case-insensitive filesystem")
    return lower, upper


@posix_only
@pytest.mark.parametrize("target", TARGETS)
def test_case_different_dir_refuses(g: Guard, target: str) -> None:
    """B1: on POSIX `/x/LB` is not the pinned `/x/lb`."""
    lower, upper = _case_pair(g.tmp)
    g.set_pin(lower)
    _assert_refused(g.run(f"check {target}", upper), "pinned in")
    _assert_refused(g.run(f"check {target}", lower, [upper]), "disagrees with the pin")


@posix_only
def test_pin_from_case_different_dir_refuses(g: Guard) -> None:
    lower, upper = _case_pair(g.tmp)
    g.set_pin(lower)
    _assert_refused(g.run("pin", upper, [lower], "--confirm", "1"), "does not override")
    assert g.pin.read_text() == f"{lower}\n"


@posix_only
def test_symlinked_spelling_matches(g: Guard) -> None:
    g.main.mkdir(parents=True)
    alias = g.tmp / "alias"
    alias.symlink_to(g.tmp / "main", target_is_directory=True)
    g.set_pin(g.main)
    _ok(g.run("check down", alias / "deploy" / "docker", [g.main]))
    _ok(g.run("check down", g.main, [alias / "deploy" / "docker"]))


def test_messages_keep_paths_as_written(g: Guard) -> None:
    g.set_pin("C:/Live/Deploy/Docker")
    result = g.run("check down", "D:/Copy/Deploy/Docker")
    _assert_refused(result, "it runs from C:/Live/Deploy/Docker (pinned in")
    assert "not D:/Copy/Deploy/Docker" in result.stderr


def test_labels_disagreeing_message_prints_pin_as_written(g: Guard) -> None:
    g.set_pin(f"{g.main}/")
    _assert_refused(g.run("check down", g.main, [g.copy]), f"disagrees with the pin {g.main}/.")


@pytest.mark.parametrize("where", ["pin", "labels"])
def test_relative_pin_or_label_never_matches(g: Guard, where: str) -> None:
    """A hand-edited `deploy/docker` resolves against the cwd, so it would match every checkout."""
    g.copy.mkdir(parents=True)
    g.set_pin("deploy/docker" if where == "pin" else g.copy)
    live = ["deploy/docker"] if where == "labels" else None
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "check", "down", "--here", str(g.copy)]
        + ["--pin", str(g.pin), "--labels-from", g.labels(live), "--compose", "echo STUB"],
        cwd=g.tmp / "copy",
        capture_output=True,
        text=True,
    )
    _assert_refused(result, "pinned in" if where == "pin" else "disagrees with the pin")


@pytest.mark.parametrize("kind", ["empty", "directory"])
def test_empty_or_directory_pin_is_reported(g: Guard, kind: str) -> None:
    if kind == "empty":
        g.set_pin("")
    else:
        g.pin.mkdir(parents=True)
    result = g.run("check down", g.main)
    _assert_refused(result, f"({g.pin} is missing, empty or unreadable)")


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
        + ["--pin", str(pinned.pin), "--labels-from", str(pinned.tmp / "absent.txt")]
        + ["--compose", "echo STUB"],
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


def test_real_lookup_asks_docker_for_all_lifeboard_containers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stopped container still owns the volumes: `-a`, the project filter and the label key."""
    guard = _load_guard()
    seen: list[list[str]] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="/x/a\n/x/a\n/x/b\n", stderr="")

    monkeypatch.setattr(guard.subprocess, "run", run)
    assert guard.read_labels(None) == ["/x/a", "/x/b"]
    (argv,) = seen
    assert argv[:2] == ["docker", "ps"]
    assert "-a" in argv
    assert argv[argv.index("--filter") + 1] == "label=com.docker.compose.project=lifeboard"
    assert argv[argv.index("--format") + 1] == (
        '{{.Label "com.docker.compose.project.working_dir"}}'
    )


# The owner's real path: real compose, the default pin, docker's answer (stubbed here).


def _owner_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> list[str]:
    """A scratch HOME whose default pin names this checkout; argv as the Makefile passes it."""
    here = str(ROOT / "deploy" / "docker")
    pin = tmp_path / ".config" / "lifeboard" / "live-dir"
    pin.parent.mkdir(parents=True)
    pin.write_text(f"{here}\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("USERPROFILE", raising=False)
    argv = ["check", target, "--here", here, "--pin", str(pin), "--default-pin"]
    return [*argv, "--compose", "docker compose"]


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("seen", [[], ["here"]], ids=["no-containers", "only-here"])
def test_owner_real_path_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str, seen: list[str]
) -> None:
    """Real compose + default pin + docker's own answer: the pinned checkout is allowed."""
    guard = _load_guard()
    argv = _owner_args(tmp_path, monkeypatch, target)
    labels = [argv[argv.index("--here") + 1]] * len(seen)
    monkeypatch.setattr(guard, "read_labels", lambda source: labels)
    assert guard.main(argv) == 0


@pytest.mark.parametrize("target", TARGETS)
def test_owner_real_path_refuses_labels_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """Control: the same real path with a container from another dir is refused."""
    guard = _load_guard()
    argv = _owner_args(tmp_path, monkeypatch, target)
    monkeypatch.setattr(guard, "read_labels", lambda source: [str(tmp_path / "other")])
    assert guard.main(argv) == 1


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


def test_pin_says_what_it_replaces(g: Guard) -> None:
    g.set_pin(g.copy)
    result = g.run("pin", g.main, None, "--confirm", "1")
    _ok(result)
    assert f"pinned {g.main} in {g.pin}, replacing {g.copy}" in result.stdout
    again = g.run("pin", g.main, None, "--confirm", "1")
    _ok(again)
    assert "replacing" not in again.stdout


def test_pin_refuses_while_stack_runs_elsewhere(g: Guard) -> None:
    _assert_refused(g.run("pin", g.copy, [g.main], "--confirm", "1"), "does not override")
    assert not g.pin.exists()


def test_pin_creates_missing_parent_dirs(g: Guard) -> None:
    g.pin = g.tmp / "no" / "such" / "live-dir"
    _ok(g.run("pin", g.main, None, "--confirm", "1"))
    assert g.pin_is(g.main)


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


@pytest.mark.parametrize("name", ["x -p lifeboard", "x\tlifeboard", "-plifeboard", " -x "])
def test_project_with_whitespace_or_dash_refuses(g: Guard, name: str) -> None:
    """`x -p lifeboard` would put a second `-p` past the guard; refused even confirmed."""
    result = g.run("check down", g.copy, UNREACHABLE, f"--project={name}", "--confirm", "1")
    assert result.returncode != 0
    assert "COMPOSE_PROJECT_NAME" in result.stderr
    assert "whitespace or starts with -" in result.stderr


# Stubbed compose with the default pin: refuse before reading anything.


@pytest.mark.parametrize("cmd", ["check down", "check up", "pin"])
def test_stubbed_with_default_pin_refuses(pinned: Guard, cmd: str) -> None:
    """Even for another project, confirmed: refused before the pin or labels are read."""
    project = ["--project", "lbtest"] if cmd.startswith("check") else []
    flags = ["--confirm", "1", *project, "--default-pin"]
    result = pinned.run(cmd, pinned.main, None, *flags)
    assert result.returncode != 0
    assert "stubbing COMPOSE needs LIVE_PIN=<scratch file>" in result.stderr
    assert pinned.pin_is(pinned.main)


@pytest.mark.parametrize("cmd", ["check down", "pin"])
def test_stub_with_explicit_default_pin_path_refuses(tmp_path: Path, cmd: str) -> None:
    """The real pin path given explicitly (no --default-pin) is still the real pin."""
    home = tmp_path / "home"
    real = home / ".config/lifeboard/live-dir"
    here = tmp_path / "main" / "deploy" / "docker"
    args = [sys.executable, str(SCRIPT), *cmd.split(), "--here", str(here), "--pin", str(real)]
    args += ["--confirm", "1", "--compose", "echo STUB", "--labels-from", UNREACHABLE]
    result = subprocess.run(
        args, capture_output=True, text=True, env={**os.environ, "HOME": str(home)}
    )
    assert result.returncode != 0
    assert "stubbing COMPOSE needs LIVE_PIN=<scratch file>" in result.stderr
    assert not real.exists()


def test_refusal_hint_is_owner_only(pinned: Guard) -> None:
    result = pinned.run("check down", pinned.copy)
    assert "Owner only" in result.stderr
    assert "`make <target> CONFIRM_LIVE=1` (a make argument; an exported value is ignored)" in (
        result.stderr
    )
    assert "Agents: stop and report this refusal" in result.stderr


# The test hooks (a scratch pin, a labels file) only when COMPOSE is `echo` and plain words.

HOOKS_NEED_ECHO = (
    'LIVE_PIN and LIVE_LABELS_FROM are test hooks and work only with COMPOSE="echo ..."'
)
NOT_STUBS = [
    "docker compose",
    "docker-compose",
    "podman compose",
    "",
    "/bin/echo STUB",
    "echoSTUB",
    "ECHO STUB",
    "echo STUB && docker compose",
    "echo STUB || docker compose",
    "echo STUB; docker compose",
    "echo STUB | docker compose",
    "echo $(docker compose)",
    "echo `docker compose`",
    "echo STUB\ndocker compose",
    'echo "STUB" docker',
]


@pytest.mark.parametrize("cmd", ["check down", "check up", "pin"])
@pytest.mark.parametrize("hooks", ["scratch-pin", "scratch-pin-and-labels", "labels"])
@pytest.mark.parametrize("compose", NOT_STUBS)
def test_test_hooks_need_echo_compose(pinned: Guard, cmd: str, hooks: str, compose: str) -> None:
    """F1: any COMPOSE but `echo` and plain words, with LIVE_PIN=<scratch> or LIVE_LABELS_FROM,
    refuses, whatever its origin."""
    args = [sys.executable, str(SCRIPT), *cmd.split(), "--here", str(pinned.main)]
    args += ["--pin", str(pinned.pin), "--confirm", "1", "--compose", compose]
    if hooks != "scratch-pin":
        args += ["--labels-from", pinned.labels([pinned.main])]
    if hooks == "labels":
        args += ["--default-pin"]
    result = subprocess.run(args, capture_output=True, text=True)
    assert result.returncode != 0
    assert HOOKS_NEED_ECHO in result.stderr
    assert "scratch" not in result.stderr
    assert pinned.pin_is(pinned.main)


@pytest.mark.parametrize("compose", ["echo STUB", "echo", "  echo STUB -x a/b.c=d:e "])
def test_echo_compose_is_a_stub(pinned: Guard, compose: str) -> None:
    _ok(pinned.run("check down", pinned.main, None, compose=compose))


SPELLINGS = {
    "exact": lambda home, link: f"{home}/.config/lifeboard/live-dir",
    "dot": lambda home, link: f"{home}/.config/lifeboard/./live-dir",
    "double-slash": lambda home, link: f"{home}/.config//lifeboard/live-dir",
    "dotdot": lambda home, link: f"{home}/.config/lifeboard/../lifeboard/live-dir",
    "trailing-slash-dir": lambda home, link: f"{home}/.config/lifeboard//live-dir",
    "symlinked-home": lambda home, link: f"{link}/.config/lifeboard/live-dir",
    "relative": lambda home, link: f"{home.name}/.config/lifeboard/live-dir",
}


@posix_only
@pytest.mark.parametrize("exists", [False, True])
@pytest.mark.parametrize("cmd", ["check down", "check up", "pin"])
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_every_spelling_of_the_real_pin_refuses(
    tmp_path: Path, spelling: str, cmd: str, exists: bool
) -> None:
    """A stub never reads or writes the real pin, however its path is spelled (HOME is scratch)."""
    home = tmp_path / "home"
    real = home / ".config/lifeboard/live-dir"
    real.parent.mkdir(parents=True)
    link = tmp_path / "homelink"
    link.symlink_to(home)
    here = tmp_path / "main" / "deploy" / "docker"
    if exists:
        real.write_text(f"{here}\n")
    before = real.read_bytes() if exists else None
    pin = SPELLINGS[spelling](home, link)
    args = [sys.executable, str(SCRIPT), *cmd.split(), "--here", str(here), "--pin", pin]
    labels = tmp_path / "no-containers.txt"
    labels.write_text("")  # docker reachable, no containers: `pin` would succeed
    args += ["--confirm", "1", "--compose", "echo STUB", "--labels-from", str(labels)]
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "HOME": str(home), "USERPROFILE": ""},
    )
    assert result.returncode != 0, (pin, result.stdout)
    assert "STUB" not in result.stdout
    assert (real.read_bytes() if real.exists() else None) == before


@posix_only
@pytest.mark.parametrize("home", ["other", "unset"])
@pytest.mark.parametrize("cmd", ["check down", "pin"])
def test_userprofile_pin_refuses_when_home_differs(tmp_path: Path, home: str, cmd: str) -> None:
    """The real pin may sit under $USERPROFILE; HOME is a different scratch dir, or unset."""
    profile = tmp_path / "profile"
    real = profile / ".config/lifeboard/live-dir"
    here = tmp_path / "main" / "deploy" / "docker"
    labels = tmp_path / "no-containers.txt"
    labels.write_text("")
    env = {k: v for k, v in os.environ.items() if k not in ("HOME", "USERPROFILE")}
    env["USERPROFILE"] = str(profile)
    if home == "other":
        env["HOME"] = str(tmp_path / "otherhome")
    args = [sys.executable, str(SCRIPT), *cmd.split(), "--here", str(here), "--pin", str(real)]
    args += ["--confirm", "1", "--compose", "echo STUB", "--labels-from", str(labels)]
    result = subprocess.run(args, capture_output=True, text=True, cwd=tmp_path, env=env)
    assert result.returncode != 0, result.stdout
    assert "stubbing COMPOSE needs LIVE_PIN=<scratch file>" in result.stderr
    assert not real.exists()


# --- Through make. ---


MAKE = shutil.which("make")
needs_make = pytest.mark.skipif(MAKE is None, reason="needs make")
# An allowed `up` and `help` run POSIX recipes; without `sh` native make uses cmd.exe.
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh (Git Bash)")


def _inherited_env() -> dict[str, str]:
    """The caller's env minus what would change make's project or flags (a test sets its own)."""
    drop = {
        "COMPOSE_PROJECT_NAME",
        "MAKEFLAGS",
        "MFLAGS",
        "MAKEOVERRIDES",
        "CONFIRM_LIVE",
        "GUARD_PY",
    }
    return {k: v for k, v in os.environ.items() if k not in drop}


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
            env={**_inherited_env(), **(env or {})},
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


COMPOSE_LINES = {
    "up": "STUB -p lifeboard -f deploy/docker/compose.yml up --build -d",
    "down": "STUB -p lifeboard -f deploy/docker/compose.yml down",
    "logs": "STUB -p lifeboard -f deploy/docker/compose.yml logs -f",
}


def _stub_lines(result: subprocess.CompletedProcess[str]) -> list[str]:
    return [line for line in result.stdout.splitlines() if line.startswith("STUB")]


@needs_make
@pytest.mark.parametrize("target", [pytest.param("up", marks=needs_sh), "down", "logs"])
def test_make_runs_the_exact_compose_command(
    tree: dict[str, Path], mpinned: Make, target: str
) -> None:
    result = mpinned(tree["main"], target)
    _runs(result)
    assert _stub_lines(result) == [COMPOSE_LINES[target]]


@needs_make
@needs_sh
@pytest.mark.parametrize("has_env", [True, False])
def test_make_up_passes_env_file_only_when_dotenv_exists(
    tree: dict[str, Path], make: Make, tmp_path: Path, has_env: bool
) -> None:
    work = tmp_path / "work"
    shutil.copytree(tree["main"], work, ignore=shutil.ignore_patterns("nested", ".env*"))
    if has_env:
        (work / ".env").write_text("PUBLIC_URL=https://localhost\n")
    make.set_pin(work / "deploy" / "docker")
    result = make(work, "up")
    _runs(result)
    line = COMPOSE_LINES["up"]
    expected = line.replace("-f deploy", "--env-file .env -f deploy") if has_env else line
    assert _stub_lines(result) == [expected]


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
@needs_sh
@posix_only
@pytest.mark.parametrize("target", TARGETS)
def test_make_other_project_is_isolated(
    tree: dict[str, Path], make: Make, tmp_path: Path, target: str
) -> None:
    """The project name reaches both the guard and compose, for every guarded target."""
    spy, seen = tmp_path / "spy-python", tmp_path / "guard-args.txt"
    spy.write_text(f'#!/bin/sh\necho "$@" >> "{seen}"\nexec "{sys.executable}" "$@"\n')
    spy.chmod(0o755)
    extra = ("COMPOSE_PROJECT_NAME=lbtest", f"GUARD_PY={spy}")
    result = make(tree["copy"], target, UNREACHABLE, *extra)
    _runs(result)
    assert _stub_lines(result) == [COMPOSE_LINES[target].replace("-p lifeboard", "-p lbtest")]
    assert f"check {target} --project=lbtest " in seen.read_text()


@needs_make
@pytest.mark.parametrize("via", ["arg", "env"])
def test_make_lifeboard_spelling_is_guarded(tree: dict[str, Path], mpinned: Make, via: str) -> None:
    if via == "arg":
        result = mpinned(tree["copy"], "down", None, "COMPOSE_PROJECT_NAME= LifeBoard")
    else:
        result = mpinned(tree["copy"], "down", env={"COMPOSE_PROJECT_NAME": "\tLife.Board "})
    _assert_refused(result)


@needs_make
@posix_only
def test_make_project_with_shell_metacharacter_stays_one_word(
    tree: dict[str, Path], make: Make
) -> None:
    """The guard accepts `x;echo`; unquoted, the shell would run `echo` as a second command."""
    result = make(tree["main"], "down", UNREACHABLE, "COMPOSE_PROJECT_NAME=x;echo")
    _runs(result)
    assert "STUB -p x;echo -f" in result.stdout


@needs_make
def test_make_project_is_stripped_for_compose(tree: dict[str, Path], mpinned: Make) -> None:
    """`-p "$(PROJECT)"` is quoted, so echo shows the tab and space unless make strips them."""
    result = mpinned(tree["main"], "down", env={"COMPOSE_PROJECT_NAME": "\tlifeboard "})
    _runs(result)
    assert "STUB -p lifeboard -f" in result.stdout


@needs_make
@pytest.mark.parametrize("via", ["arg", "env"])
@pytest.mark.parametrize("name", ["x -p lifeboard", "-plifeboard"])
def test_make_project_with_whitespace_or_dash_refuses(
    tree: dict[str, Path], make: Make, via: str, name: str
) -> None:
    if via == "arg":
        result = make(tree["copy"], "down", UNREACHABLE, f"COMPOSE_PROJECT_NAME={name}")
    else:
        result = make(tree["copy"], "down", UNREACHABLE, env={"COMPOSE_PROJECT_NAME": name})
    assert result.returncode != 0
    assert "whitespace or starts with -" in result.stderr
    assert "STUB" not in result.stdout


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
@posix_only
@pytest.mark.parametrize("fake_pin", [False, True])
@pytest.mark.parametrize("target", ["down", "logs", "pin-live"])
def test_make_stubbed_compose_needs_scratch_pin(
    tree: dict[str, Path], tmp_path: Path, target: str, fake_pin: bool
) -> None:
    """A stubbed COMPOSE with the default LIVE_PIN would read or write the owner's real pin; HOME
    is a scratch dir and docker is off PATH, so nothing real is reachable."""
    env = _no_docker_env(tmp_path)
    pin = tmp_path / ".config/lifeboard/live-dir"
    if fake_pin:
        pin.parent.mkdir(parents=True)
        pin.write_text(f"{tree['main'] / 'deploy/docker'}\n")
    result = subprocess.run(
        [MAKE or "make", target, "COMPOSE=echo STUB", f"LIVE_LABELS_FROM={UNREACHABLE}"]
        + ["CONFIRM_LIVE=1"],
        cwd=tree["main"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode != 0
    assert "stubbing COMPOSE needs LIVE_PIN=<scratch file>" in result.stderr
    assert "STUB" not in result.stdout
    assert pin.exists() == fake_pin


@needs_make
def test_make_confirm_live_only_from_the_command_line(tree: dict[str, Path], mpinned: Make) -> None:
    """An exported CONFIRM_LIVE=1 must not silently unguard later up/down/logs."""
    _runs(mpinned(tree["copy"], "down", None, "CONFIRM_LIVE=1"))
    _assert_refused(mpinned(tree["copy"], "down", None, env={"CONFIRM_LIVE": "1"}), "pinned in")


def _dry_run(tmp_path: Path, target: str) -> str:
    """`make -n <target>` in the repo root with a scratch HOME (no guarded target is reachable)."""
    env = {**_inherited_env(), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    result = subprocess.run(
        [MAKE or "make", "-n", target], cwd=ROOT, capture_output=True, text=True, env=env
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@needs_make
def test_make_check_runs_every_gate(tmp_path: Path) -> None:
    out = _dry_run(tmp_path, "check")
    steps = [
        ln
        for ln in out.splitlines()
        if re.match(r"(\S*/)?make(?:\.exe)? (lint|test|api-client-check|build|e2e)$", ln)
    ]
    gates = ["lint", "test", "api-client-check", "build", "e2e"]
    assert [ln.rsplit(" ", 1)[1] for ln in steps] == gates
    assert "@lifeboard/e2e test" in out


@needs_make
@posix_only
@pytest.mark.parametrize("gate", ["lint", "test", "api-client-check", "build", "e2e"])
def test_make_check_stops_at_the_first_failing_gate(tmp_path: Path, gate: str) -> None:
    """MAKE is a recorder that fails on `gate`: `check` must exit non-zero and run no later gate."""
    recorder, log = tmp_path / "recorder", tmp_path / "gates.txt"
    recorder.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n[ "$*" = "{gate}" ] && exit 1\nexit 0\n')
    recorder.chmod(0o755)
    env = {**_inherited_env(), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    result = subprocess.run(
        [MAKE or "make", "check", f"MAKE={recorder}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    gates = ["lint", "test", "api-client-check", "build", "e2e"]
    assert result.returncode != 0, result.stdout + result.stderr
    assert log.read_text().split() == gates[: gates.index(gate) + 1]


@needs_make
def test_make_release_migrations_writes(tmp_path: Path) -> None:
    assert "release.py line --write" in _dry_run(tmp_path, "release-migrations")


@needs_make
def test_make_lint_api_checks_scripts(tmp_path: Path) -> None:
    out = _dry_run(tmp_path, "lint-api")
    assert "ruff format --check . ../scripts" in out
    assert "ruff check . ../scripts" in out


@needs_make
@posix_only
def test_make_case_different_checkout_refuses(tree: dict[str, Path], mpinned: Make) -> None:
    """B1: a checkout at `.../Main` is not the pinned `.../main`."""
    other = tree["main"].parent / "Main"
    shutil.copytree(tree["main"], other, ignore=shutil.ignore_patterns("nested"))
    try:
        if os.path.samefile(other, tree["main"]):
            pytest.skip("case-insensitive filesystem")
        _assert_refused(mpinned(other, "down"), "pinned in")
        result = mpinned(other, "pin-live", [_live(tree)], "CONFIRM_LIVE=1")
        _assert_refused(result, "does not override")
        assert mpinned.pin.read_text() == f"{_live(tree)}\n"
    finally:
        shutil.rmtree(other)


@needs_make
@pytest.mark.parametrize("flag", ["-n", "-t"])
def test_make_dry_run_runs_nothing(tree: dict[str, Path], mpinned: Make, flag: str) -> None:
    """S1: make runs a line holding $(MAKE) even under -n/-t, so `up` must not hold one."""
    result = mpinned(tree["main"], "up", None, flag)
    assert not re.search(r"^STUB", result.stdout, re.MULTILINE), result.stdout
    assert not (tree["main"] / "deploy/docker/.env.dev-secrets").exists()


@needs_make
@needs_sh
def test_make_up_creates_dev_secrets_once(tree: dict[str, Path], mpinned: Make) -> None:
    secrets_file = tree["main"] / "deploy/docker/.env.dev-secrets"
    _runs(mpinned(tree["main"], "up"))
    text = secrets_file.read_bytes().decode()
    assert re.fullmatch(
        r"# Generated by make up\. Local only; never commit\.\n"
        r"SESSION_SECRET=[A-Za-z0-9_-]{43}\nMCP_TOKEN=[A-Za-z0-9_-]{43}\n",
        text,
    ), text
    if os.name != "nt":
        assert secrets_file.stat().st_mode & 0o777 == 0o600
    _runs(mpinned(tree["main"], "up"))
    assert secrets_file.read_bytes().decode() == text


@needs_make
@needs_sh
def test_make_up_warns_about_an_empty_secret(tree: dict[str, Path], mpinned: Make) -> None:
    env_file = tree["main"] / ".env"
    env_file.write_text("SESSION_SECRET=\n")
    try:
        result = mpinned(tree["main"], "up")
    finally:
        env_file.unlink()
    _runs(result)
    assert "warning: .env sets SESSION_SECRET or MCP_TOKEN to an empty value" in result.stdout


def _bare_env(tmp: Path) -> dict[str, str]:
    """PATH holds only `make` and `python3`: no docker, no coreutils."""
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    (bin_dir / "make").symlink_to(MAKE or "make")
    (bin_dir / "python3").symlink_to(sys.executable)
    drop = {
        "PATH",
        "SHELL",
        "MAKEFLAGS",
        "MFLAGS",
        "MAKEOVERRIDES",
        "COMPOSE_PROJECT_NAME",
        "COMPOSE",
        "LIVE_PIN",
        "LIVE_LABELS_FROM",
        "CONFIRM_LIVE",
        "GUARD_PY",
    }
    env = {k: v for k, v in os.environ.items() if k not in drop}
    return {**env, "PATH": str(bin_dir)}


@needs_make
@posix_only
def test_make_with_only_make_and_python_on_path(tree: dict[str, Path], mpinned: Make) -> None:
    """S3: no coreutils on PATH; the round-2 guard (printf, tr) failed open here."""
    stub = "COMPOSE=echo STUB"
    labels = mpinned.tmp / "labels.txt"
    labels.write_text("")
    result = subprocess.run(
        [MAKE or "make", "down", stub, f"LIVE_PIN={mpinned.pin}", f"LIVE_LABELS_FROM={labels}"],
        cwd=tree["copy"],
        capture_output=True,
        text=True,
        env=_bare_env(mpinned.tmp),
    )
    _assert_refused(result, "pinned in")


def _no_docker_env(tmp: Path) -> dict[str, str]:
    """`env -i HOME=<tmp> PATH=<make and python3 only>`: no docker binary can be found, so a
    guard that lets real compose through fails with 127, never reaching the real stack."""
    bin_dir = tmp / "bin-no-docker"
    bin_dir.mkdir()
    (bin_dir / "make").symlink_to(MAKE or "make")
    (bin_dir / "python3").symlink_to(sys.executable)
    return {"HOME": str(tmp), "PATH": str(bin_dir)}


@needs_make
@posix_only
@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("hooks", ["scratch-pin", "scratch-pin-and-labels", "labels"])
@pytest.mark.parametrize("via", ["arg", "env"])
@pytest.mark.parametrize(
    "compose",
    ["docker compose", "docker-compose", "podman compose", "echo STUB && docker compose"],
)
def test_make_real_compose_with_test_hooks_refuses(
    tree: dict[str, Path], mpinned: Make, target: str, hooks: str, via: str, compose: str
) -> None:
    """F1: COMPOSE other than `echo ...`, from the command line or the environment, with a test
    hook refuses before compose runs."""
    labels = mpinned.tmp / "labels.txt"
    labels.write_text("")
    env = _no_docker_env(mpinned.tmp)
    args = [MAKE or "make", target]
    if via == "arg":
        args.append(f"COMPOSE={compose}")
    else:
        env["COMPOSE"] = compose
    if hooks != "labels":
        args.append(f"LIVE_PIN={mpinned.pin}")
    if hooks != "scratch-pin":
        args.append(f"LIVE_LABELS_FROM={labels}")
    result = subprocess.run(args, cwd=tree["main"], capture_output=True, text=True, env=env)
    out = result.stdout + result.stderr
    assert result.returncode != 0, out
    assert HOOKS_NEED_ECHO in result.stderr, out
    assert "not found" not in out


@needs_make
def test_make_env_echo_compose_is_a_stub(tree: dict[str, Path], mpinned: Make) -> None:
    """S2: `COMPOSE="echo ..." make` (env) is a stub too."""
    labels = mpinned.tmp / "labels.txt"
    labels.write_text("")
    result = subprocess.run(
        [MAKE or "make", "down", f"LIVE_PIN={mpinned.pin}", f"LIVE_LABELS_FROM={labels}"],
        cwd=tree["main"],
        capture_output=True,
        text=True,
        env={**_inherited_env(), "COMPOSE": "echo STUB"},
    )
    _runs(result)


def _cmd_exe_env() -> dict[str, str]:
    """PATH with make, python and Windows only: no `sh`, so native make runs recipes in cmd.exe."""
    keep = [str(Path(MAKE or "make").parent), str(Path(sys.executable).parent)]
    windir = os.environ.get("SYSTEMROOT", r"C:\Windows")
    path = os.pathsep.join([*keep, rf"{windir}\System32", windir])
    assert shutil.which("sh", path=path) is None, path
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        not in {"PATH", "SHELL", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "COMPOSE_PROJECT_NAME"}
    }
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
    for target in ("up", "down", "logs"):
        result = make(tree["copy"], target, None, "-i")
        assert "STUB" not in result.stdout, result.stdout


RECORDER = f"""#!{sys.executable}
import json, sys
with open(sys.argv[0] + ".json", "a") as out:
    out.write(json.dumps(sys.argv[1:]) + "\\n")
"""


@needs_make
@needs_sh
@posix_only
@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("who", ["home", "userprofile", "empty-home"])
def test_make_wires_the_real_pin_into_the_guard(
    tree: dict[str, Path], tmp_path: Path, target: str, who: str
) -> None:
    """The Makefile hands the guard the owner's pin and compose, with no test hooks."""
    recorder, compose = tmp_path / "recorder.py", tmp_path / "compose.sh"
    recorder.write_text(RECORDER)
    compose.write_text('#!/bin/sh\necho "COMPOSE-RAN $*"\n')
    recorder.chmod(0o755)
    compose.chmod(0o755)
    env = _no_docker_env(tmp_path)  # HOME is the scratch dir
    base = tmp_path
    if who != "home":
        base = tmp_path / "profile"
        env["USERPROFILE"] = str(base)
        if who == "userprofile":
            del env["HOME"]
        else:
            env["HOME"] = ""
    result = subprocess.run(
        [MAKE or "make", target, f"GUARD={recorder}", f"COMPOSE={compose}"],
        cwd=tree["main"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    lines = (tmp_path / "recorder.py.json").read_text().splitlines()
    (argv,) = [json.loads(line) for line in lines]
    assert argv[:2] == ["check", target]
    assert argv[argv.index("--pin") + 1] == f"{base}/.config/lifeboard/live-dir"
    assert "--default-pin" in argv
    assert "--labels-from" not in argv
    assert argv[argv.index("--compose") + 1] == str(compose)
    ran = [x for x in result.stdout.splitlines() if x.startswith("COMPOSE-RAN")]
    assert ran == ["COMPOSE-RAN " + COMPOSE_LINES[target].removeprefix("STUB ")]
