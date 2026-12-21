"""Scaffold a plugin: `make new-plugin id=<id> [name="<Name>"]`.

The template is the dummy plugin's two folders. Every check still lints and type-checks them,
but neither registry lists them; the generated plugin is the one that gets registered. Everything
is checked and computed before the first write; if a later step fails, the output says what was
written and how to undo it. Standard library only, plus the registry rules from `lifeboard`.
"""

import ast
import builtins
import keyword
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from lifeboard.core.registry import RESERVED_IDS, SLUG

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = "dummy"
SERVER, WEB = "api/lifeboard/plugins", "web/plugins"
SERVER_REGISTRY, WEB_REGISTRY = "api/lifeboard/core/registry.py", "web/shell/src/registry.ts"
LOCKFILE = "web/pnpm-lock.yaml"
SKIP_DIRS = {"node_modules", "__pycache__", "dist"}
MAX_ID, MAX_NAME = 20, 40  # longer ones push strings past the 100 column limit

# Both registries bind the id as a variable name. `undefined`, `eval`, `arguments`, `escape`,
# `unescape` and `constructor` are not reserved, but binding them is an error in a module or Biome.
JS_WORDS = """
arguments async await break case catch class const constructor continue debugger default
delete do else enum escape eval export extends false finally for function if implements import
in instanceof interface let new null package private protected public return static
super switch this throw true try typeof undefined unescape var void while with yield
"""
# The roadmap plans an Email plugin, and lifeboard.plugins.email does not hide the stdlib module.
STDLIB_OK = {"email"}
IGNORED_DIRS = {"data", "dist"}  # .gitignore would hide the plugin's folder
WINDOWS_DEVICES = {"con", "prn", "aux", "nul"}
WINDOWS_DEVICES |= {f"{device}{n}" for device in ("com", "lpt") for n in range(1, 10)}

Run = Callable[[list[str], Path], None]

# The template reads its route through a local type, because an unregistered plugin has no path in
# the generated client. A generated plugin is registered, so after `make api-client` it is typed.
USE_HELLO = """import { createApiClient } from "@lifeboard/api-client";
import { useEffect, useState } from "react";

export function useHello() {
  const [message, setMessage] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    createApiClient(window.location.origin)
      .GET("/api/ID/hello")
      .then(({ data }) => {
        if (cancelled) return;
        if (data) setMessage(data.message);
        else setFailed(true);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, []);
  return { message, failed };
}
"""


class Refused(Exception):
    """Nothing was written."""


def check_id(id: str) -> None:
    if not id:
        raise Refused('missing id. Usage: make new-plugin id=<id> [name="<Name>"]')
    if not SLUG.fullmatch(id) or len(id) > MAX_ID:
        raise Refused(
            f"id {ascii(id)} must be a lowercase letter, then lowercase letters and digits, "
            f"{MAX_ID} characters at most"
        )
    reasons = {
        "is reserved for the core": id in RESERVED_IDS,
        "is a Python keyword": keyword.iskeyword(id) or keyword.issoftkeyword(id),
        "is a Python builtin": id in dir(builtins),
        "is a Python standard library module": id in sys.stdlib_module_names - STDLIB_OK,
        "is a reserved word in JavaScript": id in JS_WORDS.split(),
        "is a folder name that .gitignore ignores": id in IGNORED_DIRS,
        "is a device name on Windows": id in WINDOWS_DEVICES,
    }
    for reason, applies in reasons.items():
        if applies:
            raise Refused(f"id {id!r} {reason}; pick another")


def check_name(name: str) -> None:
    """The name is pasted into Python strings and JSX text, so refuse what either would parse.

    `?` too: a native Windows make passes one for each character outside the ANSI code page.
    """
    ok = name.isprintable() and not set(name) & set('"\\<>{};?') and name[0].isalnum()
    comment = re.search(r"(?<!:)//|/\*", name)  # Biome refuses these in JSX text; a URL is fine
    if not ok or comment or len(name) > MAX_NAME:
        raise Refused(
            f"name {ascii(name)} must start with a letter or digit, be at most {MAX_NAME} "
            'characters, and have no " \\ < > { } ; ? // /* or control characters (if make turned '
            "other characters into ?, scaffold with a plain name and edit it afterwards)"
        )


def check_unused(root: Path, id: str) -> None:
    for folder in (f"{SERVER}/{id}", f"{WEB}/{id}"):
        if (root / folder).exists():
            raise Refused(f"{folder} already exists (delete it if only ignored files are left)")
    # Importing the plugin under such a name fails the linter (F402).
    loops = [
        n for n in ast.walk(ast.parse(_read(root / SERVER_REGISTRY))) if isinstance(n, ast.For)
    ]
    if id in {n.id for loop in loops for n in ast.walk(loop.target) if isinstance(n, ast.Name)}:
        raise Refused(f"id {id!r} is a loop variable in {SERVER_REGISTRY}; pick another")
    for registry, text in ((SERVER_REGISTRY, f"{id}.plugin"), (WEB_REGISTRY, f"plugin-{id}")):
        if re.search(rf"\b{re.escape(text)}\b", _read(root / registry)):
            raise Refused(f"{registry} already lists {id!r}")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def rename(text: str, id: str, name: str) -> str:
    """DummyHello -> <Id>Hello, then a lone Dummy -> the display name, and dummy -> the id."""
    new = {"Dummy": name, "dummy": id}
    return re.sub(
        r"Dummy(?=[A-Z])|Dummy|dummy",
        lambda m: id.capitalize() if text[m.end() : m.end() + 1].isupper() else new[m[0]],
        text,
    )


def copies(root: Path, id: str, name: str) -> dict[str, str]:
    """New file -> content, for both sides."""
    out = {}
    for side in (SERVER, WEB):
        template = root / side / TEMPLATE
        for folder, dirs, files in template.walk():
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for file in sorted(files):
                path = folder / file
                rel = path.relative_to(template).as_posix()
                text = USE_HELLO.replace("ID", id) if rel == "src/useHello.ts" else _read(path)
                out[f"{side}/{id}/{rename(rel, id, name)}"] = rename(text, id, name)
    return out


def _insert(path: str, text: str, before: str, line: str) -> str:
    """`line` in front of the first match of `before`."""
    match = re.search(before, text, re.M)
    if not match:
        raise Refused(f"{path} does not look as expected (no match for {before!r})")
    return text[: match.start()] + line + text[match.start() :]


def registrations(root: Path, id: str) -> dict[str, str]:
    """Both registries with the plugin added. ruff and Biome then sort and wrap the result."""
    py, ts = _read(root / SERVER_REGISTRY), _read(root / WEB_REGISTRY)
    py_import = f"from lifeboard.plugins import {id}\n"
    ts_import = f'import {id} from "@lifeboard/plugin-{id}";\n'
    py = _insert(SERVER_REGISTRY, py, r"^from lifeboard\.plugins import ", py_import)
    py = _insert(SERVER_REGISTRY, py, r"(?<=,\n)\]\n", f"    {id}.plugin,\n")
    ts = _insert(WEB_REGISTRY, ts, r'^import \w+ from "@lifeboard/plugin-', ts_import)
    ts = _insert(WEB_REGISTRY, ts, r"(?<=\w),?\s*\];", f", {id}")
    return {SERVER_REGISTRY: py, WEB_REGISTRY: ts}


def run_step(command: list[str], cwd: Path) -> None:
    print(f"+ {' '.join(command)}", flush=True)
    subprocess.run([shutil.which(command[0]) or command[0], *command[1:]], cwd=cwd, check=True)


def steps(id: str, pnpm: list[str]) -> list[tuple[list[str], str]]:
    """(command, folder to run it in): format the Python, link the package, format the web side.

    Only import sorting is fixed before formatting: a line that is still too long may be one
    the formatter wraps.
    """
    ruff = [sys.executable, "-m", "ruff"]
    python = [f"lifeboard/plugins/{id}", "lifeboard/core/registry.py"]
    web = [f"plugins/{id}", "shell/src/registry.ts"]
    return [
        ([*ruff, "check", "--quiet", "--select=I", "--fix", *python], "api"),
        ([*ruff, "format", "--quiet", *python], "api"),
        # pnpm freezes the lockfile when CI is set; here it has to change.
        ([*pnpm, "install", "--no-frozen-lockfile"], "web"),
        ([*pnpm, "exec", "biome", "check", "--write", *web], "web"),
    ]


def undo(id: str, touched: list[str]) -> str:
    written = "\n".join(f"  {path}" for path in touched)
    return f"""Written so far:
{written}

To undo:
  rm -rf {SERVER}/{id} {WEB}/{id}
  in {SERVER_REGISTRY}: remove `{id}` from the import and `{id}.plugin` from PLUGINS
  in {WEB_REGISTRY}: remove the `{id}` import and `{id}` from plugins
  cd web && pnpm install --no-frozen-lockfile   (takes the package out of pnpm-lock.yaml)
If those files had no other changes: git checkout -- {SERVER_REGISTRY} {WEB_REGISTRY} {LOCKFILE}
"""


def next_steps(id: str) -> str:
    return f"""
Plugin '{id}' is in place: {SERVER}/{id}, {WEB}/{id}, one line in each registry.

Next (docs/plugins/authoring.md):
  1. Replace the example description, route, summary and UI with your own.
  2. Tables? List them in the plugin's `tables`, then: make migration m="{id} tables"
     Review it, set SCHEMA_HEAD in api/lifeboard/core/db.py, then: make release-migrations
  3. make api-client
  4. Commit, including {LOCKFILE} and web/api-client.
  5. make check   (after the commit: it fails while web/api-client is uncommitted)
"""


def main(env: Mapping[str, str], root: Path = ROOT, run: Run = run_step) -> int:
    id = env.get("NEW_PLUGIN_ID", "")
    name = env.get("NEW_PLUGIN_NAME", "").strip() or id.capitalize()
    pnpm = env.get("PNPM") or "pnpm"
    try:
        check_id(id)
        check_name(name)
        check_unused(root, id)
        files = copies(root, id, name) | registrations(root, id)
    except (Refused, OSError, UnicodeError) as exc:
        print(f"new-plugin: {exc}. Nothing was written.", file=sys.stderr)
        return 2

    touched: list[str] = []
    try:
        for path, text in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            touched.append(path)
            (root / path).write_text(text, encoding="utf-8", newline="\n")
        for command, cwd in steps(id, [pnpm] if shutil.which(pnpm) else pnpm.split()):
            if "install" in command:
                touched += [LOCKFILE, f"{WEB}/{id}/node_modules"]
            run(command, root / cwd)
    except (OSError, subprocess.CalledProcessError, KeyboardInterrupt) as exc:
        why = str(exc) or type(exc).__name__
        print(f"\nnew-plugin: failed: {why}\n\n{undo(id, touched)}", file=sys.stderr)
        return 1
    print(next_steps(id))
    return 0


if __name__ == "__main__":
    sys.exit(main(os.environ))
