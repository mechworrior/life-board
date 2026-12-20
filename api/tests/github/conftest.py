"""A made-up GitHub behind httpx.MockTransport. Nothing here comes from a real account."""

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings
from lifeboard.plugins.github import refresh as refresh_module
from lifeboard.plugins.github.client import API_URL, GithubClient, new_http_client

API_DIR = Path(__file__).resolve().parents[2]
TOKEN = "made-up-token-for-tests"
ME = "octo-tony"
NOW = datetime(2026, 1, 10, 12, tzinfo=UTC)


def item(repo: str, number: int, pr: bool = True, **over: Any) -> dict[str, Any]:
    """One search result, with the fields the plugin reads and some it doesn't."""
    kind = "pull" if pr else "issues"
    out = {
        "number": number,
        "title": f"Change {number}",
        "html_url": f"https://github.com/{repo}/{kind}/{number}",
        "repository_url": f"{API_URL}/repos/{repo}",
        "user": {"login": ME},
        "created_at": f"2026-01-{number % 28 + 1:02d}T00:00:00Z",
        "updated_at": "2026-01-09T00:00:00Z",
        "draft": False,
        "body": "ignored",
        **over,
    }
    return {**out, "pull_request": {}} if pr else out


def run(conclusion: str | None, workflow: int = 1, number: int = 1, **over: Any) -> dict[str, Any]:
    return {
        "workflow_id": workflow,
        "event": "pull_request",
        "run_number": number,
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        **over,
    }


class FakeGithub:
    """Answers like api.github.com. `answers` overrides one path with a response (or a
    function that makes one, or an exception to raise); everything asked for is in `calls`."""

    def __init__(self) -> None:
        self.login = ME
        # What each search finds, by kind, whatever its owner: a server that ignores `user:`.
        self.prs: list[dict[str, Any]] = []
        self.reviews: list[dict[str, Any]] = []
        self.issues: list[dict[str, Any]] = []
        self.runs: dict[str, list[dict[str, Any]]] = {}  # "owner/repo#1" -> workflow runs
        self.statuses: dict[str, str] = {}  # "owner/repo#1" -> combined state
        # Searches (their text holds one of these) that GitHub cuts short, or refuses with 422.
        self.cut_short: set[str] = set()
        self.refused: set[str] = set()
        self.answers: dict[str, httpx.Response | Exception | Callable[[], httpx.Response]] = {}
        self.calls: list[httpx.Request] = []

    def searches(self) -> list[str]:
        return [c.url.params["q"] for c in self.calls if c.url.path == "/search/issues"]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        answer = self.answers.get(path)
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return answer() if callable(answer) else answer
        if path == "/user":
            return httpx.Response(200, json={"login": self.login, "id": 1})
        if path == "/search/issues":
            return self._search(request)
        _, _, owner, repo, *rest = path.split("/")
        if rest[0] == "pulls":
            sha = f"{int(rest[1]):040x}"
            return httpx.Response(200, json={"number": int(rest[1]), "head": {"sha": sha}})
        if rest == ["actions", "runs"]:
            found = self.runs.get(self._key(owner, repo, request.url.params["head_sha"]), [])
            return httpx.Response(200, json={"total_count": len(found), "workflow_runs": found})
        if rest[0] == "commits" and rest[2] == "status":
            state = self.statuses.get(self._key(owner, repo, rest[1]))
            body = {"state": state or "pending", "total_count": 1 if state else 0}
            return httpx.Response(200, json=body)
        raise AssertionError(f"unexpected request {request.url}")

    @staticmethod
    def _key(owner: str, repo: str, sha: str) -> str:
        return f"{owner}/{repo}#{int(sha, 16)}"

    def _search(self, request: httpx.Request) -> httpx.Response:
        query = request.url.params["q"]
        found = (
            self.issues
            if "is:issue" in query
            else self.reviews
            if "review-requested:" in query
            else self.prs
        )
        if any(part in query for part in self.refused):
            return httpx.Response(422, json={"message": "Validation Failed"})
        size, page = int(request.url.params["per_page"]), int(request.url.params["page"])
        body = {
            "total_count": len(found),
            "incomplete_results": any(part in query for part in self.cut_short),
            "items": found[size * (page - 1) : size * page],
        }
        return httpx.Response(200, json=body)


@pytest.fixture
def github() -> FakeGithub:
    return FakeGithub()


@pytest.fixture
def github_session(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    """A session on a fresh migrated database, with a token set."""
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    get_settings.cache_clear()
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with Session(get_engine()) as session:
        yield session
    get_engine().dispose()


@pytest.fixture
def refresh(github: FakeGithub, github_session: Session):
    """refresh(now=...) runs one refresh against the fake GitHub."""

    def go(now: datetime = NOW, token: str = TOKEN) -> None:
        async def main() -> None:
            async with new_http_client(token, httpx.MockTransport(github.handle)) as http:
                await refresh_module.refresh(github_session, GithubClient(http), now)

        asyncio.run(main())
        github_session.expire_all()

    return go
