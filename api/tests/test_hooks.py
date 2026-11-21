"""The PreToolUse hook that blocks hand edits of the generated API client files."""

import json
import os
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
