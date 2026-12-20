"""The PreToolUse hook that blocks hand edits of the generated API client files."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "protect-generated.mjs"
NODE = shutil.which("node")
GENERATED = ["web/api-client/openapi.json", "web/api-client/src/schema.d.ts"]

pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")


def _run(tool: str, file_path: str) -> subprocess.CompletedProcess[str]:
    payload = {"tool_name": tool, "tool_input": {"file_path": file_path}, "cwd": str(ROOT)}
    return subprocess.run(
        [NODE or "node", str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)},
    )


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
@pytest.mark.parametrize("target", GENERATED)
@pytest.mark.parametrize("form", ["absolute", "relative", "dot", "dotdot", "double-slash"])
def test_generated_paths_are_blocked(tool: str, target: str, form: str) -> None:
    path = {
        "absolute": str(ROOT / target),
        "relative": target,
        "dot": f"./{target}",
        "dotdot": target.replace("web/", "web/shell/../", 1),
        "double-slash": target.replace("web/", "web//", 1),
    }[form]
    result = _run(tool, path)
    assert result.returncode == 2, (path, result.stderr)
    assert "make api-client" in result.stderr


@pytest.mark.parametrize(
    "path", ["web/api-client/openapi.json.bak", "web/api-client/src/index.ts", "api/Makefile"]
)
def test_other_paths_are_allowed(path: str) -> None:
    assert _run("Edit", path).returncode == 0


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
def test_settings_wire_the_hook_to_every_edit_tool(tool: str) -> None:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text())
    wired = [
        entry
        for entry in settings["hooks"]["PreToolUse"]
        if re.fullmatch(entry["matcher"], tool)
        and any(".claude/hooks/protect-generated.mjs" in h["command"] for h in entry["hooks"])
    ]
    assert wired, f"no PreToolUse hook runs protect-generated.mjs for {tool}"
    assert HOOK.is_file()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
@pytest.mark.parametrize(("path", "code"), [(GENERATED[1], 2), ("api/Makefile", 0)])
def test_configured_hook_command_runs_and_decides(
    tool: str, path: str, code: int, tmp_path: Path
) -> None:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text())
    [command] = [
        h["command"]
        for entry in settings["hooks"]["PreToolUse"]
        if re.fullmatch(entry["matcher"], tool)
        for h in entry["hooks"]
    ]
    payload = {"tool_name": tool, "tool_input": {"file_path": path}, "cwd": str(ROOT)}
    result = subprocess.run(
        # which(), not a bare "bash": Windows starts System32's WSL bash before looking at PATH.
        [shutil.which("bash") or "bash", "-c", command],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)},
    )
    assert result.returncode == code, (command, result.stderr)


DENY = [
    "Read(/.env)",
    "Read(/deploy/docker/.env.dev-secrets)",
    "Read(/data/**)",
    "Read(//var/lib/docker/volumes/**)",
    "Bash(docker compose*down*-v*)",
    "Bash(docker compose*down*--volumes*)",
    "Bash(docker-compose*down*-v*)",
    "Bash(docker-compose*down*--volumes*)",
    "Bash(docker volume rm*)",
    "Bash(docker volume remove*)",
    "Bash(docker system prune*--volumes*)",
    "Bash(docker volume prune*)",
]
ASK = ["Bash(git push*)", "Bash(docker compose*)", "Bash(docker-compose*)"]


def test_settings_keep_the_deny_and_ask_rules() -> None:
    perms = json.loads((ROOT / ".claude" / "settings.json").read_text())["permissions"]
    assert perms["deny"] == DENY
    assert perms["ask"] == ASK
