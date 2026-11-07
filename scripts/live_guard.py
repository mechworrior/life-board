"""Live-stack guard for `make up/down/logs/pin-live` (stdlib only).

Compose project `lifeboard` holds Tony's live data in its volumes. Fail closed: run only from
the directory in the pin file, and only if no container's working_dir label disagrees.
Exit 0 allows; anything else (a refusal, a crash, python missing) stops make.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

LIVE = "lifeboard"
UNREACHABLE = "UNREACHABLE"  # --labels-from value that simulates docker failing (tests)
DOCKER_PS = [
    "docker",
    "ps",
    "-a",
    "--filter",
    f"label=com.docker.compose.project={LIVE}",
    "--format",
    '{{.Label "com.docker.compose.project.working_dir"}}',
]
HINT = "Set COMPOSE_PROJECT_NAME for an isolated stack, or CONFIRM_LIVE=1 if you mean it"
PIN_ONCE = "Run `make pin-live CONFIRM_LIVE=1` from the live checkout once"


class Refused(Exception):
    pass


def norm(path: str) -> str:
    """One spelling per directory: `C:\\X\\`, `c:/x` and `/c/x` all become `c:/x`."""
    p = path.strip().replace("\\", "/")
    p = re.sub(r"^/([a-zA-Z])(/|$)", r"\1:/", p)
    return p.rstrip("/").casefold()


def native(path: str) -> str:
    """`/c/x` (Git Bash) as a path Windows python can open."""
    if os.name == "nt":
        return re.sub(r"^/([a-zA-Z])/", r"\1:/", path)
    return path


def project(name: str) -> str:
    """The project name as compose normalises it; empty means the default `lifeboard`."""
    return re.sub(r"[^a-z0-9_-]", "", name.strip().lower()) or LIVE


def lines(text: str) -> list[str]:
    """Unique non-empty lines, in order (one label per container repeats)."""
    return list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))


def read_labels(source: str | None) -> list[str] | None:
    """Working dirs of `lifeboard` containers as written; None when docker is unreachable."""
    if source == UNREACHABLE:
        return None
    try:
        if source is not None:
            return lines(Path(native(source)).read_text(errors="replace"))
        done = subprocess.run(DOCKER_PS, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return lines(done.stdout) if done.returncode == 0 else None


def read_pin(pin: str) -> list[str]:
    try:
        return lines(Path(native(pin)).read_text(errors="replace"))
    except (OSError, ValueError):
        return []


def labels_ok(labels: list[str] | None, here: str) -> bool:
    return labels is not None and {norm(d) for d in labels} <= {norm(here)}


def check(args: argparse.Namespace) -> str:
    if project(args.project) != LIVE:
        return ""
    if args.confirm == "1":
        return ""
    labels = read_labels(args.labels_from)
    pin = read_pin(args.pin)
    if labels is None:
        why = "could not list its containers (is docker running?)"
    elif not pin:
        why = f"no live checkout is pinned ({args.pin} is missing). {PIN_ONCE}"
    elif {norm(d) for d in pin} != {norm(args.here)}:
        why = f"it runs from {' '.join(pin)} (pinned in {args.pin}), not {args.here}. Run it there"
    elif not labels_ok(labels, args.here):
        why = (
            f"its containers run from {' '.join(labels)}, which disagrees with the pin {args.here}"
        )
    else:
        return ""
    raise Refused(
        f"refusing {args.target}: compose project `{LIVE}` holds live data and {why}. {HINT}"
    )


def pin(args: argparse.Namespace) -> str:
    if args.confirm != "1":
        raise Refused(
            f"refusing pin-live: it makes {args.here} the checkout that owns the live data. "
            "Rerun with CONFIRM_LIVE=1 from the live checkout"
        )
    labels = read_labels(args.labels_from)
    if labels is None:
        why = "could not list its containers (is docker running?)"
    elif not labels_ok(labels, args.here):
        why = f"containers of `{LIVE}` run from {' '.join(labels)}, not {args.here}. Run it there"
    else:
        target = Path(native(args.pin))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"{args.here}\n")
        return f"pinned {args.here} in {args.pin}"
    raise Refused(
        f"refusing pin-live: {why}. The pin guards live data; CONFIRM_LIVE=1 does not override this"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    check_p = sub.add_parser("check")
    check_p.add_argument("target", choices=["up", "down", "logs"])
    check_p.add_argument("--project", default="")
    pin_p = sub.add_parser("pin")
    for p in (check_p, pin_p):
        p.add_argument("--here", required=True, help="$(CURDIR)/deploy/docker")
        p.add_argument("--pin", required=True, help="the pin file")
        p.add_argument("--confirm", default="", help="only exactly 1 counts")
        p.add_argument("--labels-from", help=f"test stub: a file of label dirs, or {UNREACHABLE}")
        p.add_argument("--stubbed", action="store_true", help="COMPOSE is overridden")
        p.add_argument("--default-pin", action="store_true", help="LIVE_PIN is the real pin")
    args = parser.parse_args(argv)
    try:
        # A stubbed compose (tests) must never read or write the real pin.
        if args.stubbed and args.default_pin:
            raise Refused(
                "refusing: stubbing COMPOSE needs LIVE_PIN=<scratch file>; never touch the real pin"
            )
        message = check(args) if args.cmd == "check" else pin(args)
    except Refused as refused:
        print(refused, file=sys.stderr)
        return 1
    if message:
        print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
