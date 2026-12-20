"""`make dev` serves the SPA from Vite and proxies /api, so the API's PUBLIC_URL must default to the
Vite origin the browser is on; otherwise no passkey can register or sign in."""

import re
from pathlib import Path

from lifeboard.core.settings import Settings, require_config

ROOT = Path(__file__).resolve().parents[2]


def _recipe(target: str) -> str:
    """The recipe of a Makefile target, continuation lines joined."""
    lines = (ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{target}:"))
    body = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        body.append(line.strip().removesuffix("\\"))
    return " ".join(body)


def _vite_server() -> str:
    config = (ROOT / "web/shell/vite.config.ts").read_text(encoding="utf-8")
    match = re.search(r"\bserver:\s*\{(.*?)\n  \},", config, flags=re.DOTALL)
    assert match, "no server block in vite.config.ts"
    return match.group(1)


def test_dev_api_public_url_defaults_to_the_vite_origin() -> None:
    match = re.search(r'PUBLIC_URL="\$\$\{PUBLIC_URL:-([^}"]+)\}"', _recipe("dev-api"))
    assert match, "dev-api must default PUBLIC_URL"
    settings = Settings(public_url=match.group(1))
    require_config(settings)  # a PUBLIC_URL the app accepts

    server = _vite_server()
    port = re.search(r"\bport:\s*(\d+)", server)
    assert port, "vite.config.ts must fix the dev server port"
    assert re.search(r"\bstrictPort:\s*true\b", server), "a busy port must not move Vite"
    assert settings.origin == f"http://localhost:{port.group(1)}"


def test_vite_proxies_the_api_and_mcp() -> None:
    proxy = re.search(r"\bproxy:(.*?),\n\s*\),|\bproxy:\s*\{(.*?)\}", _vite_server(), re.DOTALL)
    assert proxy
    for path in ("/api", "/mcp"):
        assert f'"{path}"' in proxy.group(0)


def test_dev_runs_the_api_recipe() -> None:
    assert "dev-api" in _recipe("dev")
