"""Read-only GitHub REST client. It sends GET requests to api.github.com and nothing else."""

import asyncio
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated, Any

import httpx
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, ValidationError

from lifeboard.plugins.github.models import Ci, ErrorKind, GithubItem, Kind

API_URL = "https://api.github.com"
REQUEST_TIMEOUT_S = 30.0  # for a whole answer; httpx's own limit is per read
MAX_BYTES = 20 * 1024 * 1024  # 50 results, each with a body of at most 64 Ki characters, fit
PER_PAGE = 50
MAX_PAGES = 4
MAX_TITLE = 300

_LOGIN = re.compile(r"[A-Za-z0-9_-]{1,100}")
_REPO_URL = re.compile(r"https://api\.github\.com/repos/([A-Za-z0-9_-]+)/([A-Za-z0-9._-]{1,100})")
_SHA = re.compile(r"[0-9a-f]{40,64}")
_PASSING = {"success", "neutral", "skipped"}
_FAILING = {"failure", "timed_out", "startup_failure", "cancelled", "action_required", "error"}

# The search qualifiers that find each kind for a login.
_QUERIES: dict[Kind, str] = {
    "pr": "is:pr author",
    "review": "is:pr review-requested",
    "issue": "is:issue assignee",
}


class GithubError(Exception):
    """The refresh can't go on. Holds no text from GitHub, which could quote what we sent."""

    def __init__(self, kind: ErrorKind, response: httpx.Response | None = None) -> None:
        super().__init__(kind)
        self.kind: ErrorKind = kind
        self.headers = response.headers if response is not None else httpx.Headers()


class NotReadable(Exception):
    """This one thing is missing or closed to the token; the rest may still work."""

    def __init__(self, status: int) -> None:
        super().__init__(str(status))
        self.status = status


# Loading the CA bundle takes 0.1 s or more.
_ssl_context = lru_cache(maxsize=1)(httpx.create_ssl_context)


def sendable(token: str) -> bool:
    """Whether a header can carry it. httpx's error for one it can't would quote the token."""
    return all("!" <= c <= "~" for c in token)


def new_http_client(
    token: str, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """The caller closes it. Redirects are not followed, so the token stays with GitHub."""
    return httpx.AsyncClient(
        timeout=10,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "life-board",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        verify=_ssl_context(),
        transport=transport,
    )


def _utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError("outside the calendar in UTC") from None


_Time = Annotated[AwareDatetime, AfterValidator(_utc)]


class _User(BaseModel):
    login: str


class _Result(BaseModel):
    """The parts we use of one search result."""

    number: int = Field(ge=1, le=2**53 - 1)
    title: str
    repository_url: str
    user: _User | None  # null when the account is gone
    created_at: _Time
    updated_at: _Time
    draft: bool = False
    pull_request: dict[str, Any] | None = None


class _Page(BaseModel):
    total_count: int
    incomplete_results: bool
    items: list[Any]


class _Head(BaseModel):
    sha: str = Field(pattern=f"^{_SHA.pattern}$")


class _Pull(BaseModel):
    head: _Head


class _Run(BaseModel):
    workflow_id: int
    event: str
    run_number: int
    conclusion: str | None


class _Runs(BaseModel):
    workflow_runs: list[_Run]


class _CombinedStatus(BaseModel):
    state: str
    total_count: int


def plain(text: str) -> str:
    """One line of printable text: no control, direction or lone surrogate characters."""
    line = " ".join(text.split())
    return "".join(c for c in line if c.isprintable())[:MAX_TITLE].strip()


class GithubClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _get[M: BaseModel](self, model: type[M], path: str, **params: str | int) -> M:
        try:
            async with (
                asyncio.timeout(REQUEST_TIMEOUT_S),
                self._http.stream("GET", f"{API_URL}{path}", params=params) as response,
            ):
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise GithubError("unexpected")
        except httpx.DecodingError:
            raise GithubError("unexpected") from None
        except (httpx.HTTPError, TimeoutError):
            raise GithubError("unreachable") from None
        _check(response, bytes(body))
        try:
            return model.model_validate(json.loads(body))
        except (ValueError, RecursionError):  # ValidationError and bad UTF-8 are ValueErrors
            raise GithubError("unexpected") from None

    async def login(self) -> str:
        """The account the token belongs to."""
        try:
            user = await self._get(_User, "/user")
        except NotReadable as exc:
            raise GithubError("forbidden" if exc.status == 403 else "unexpected") from None
        if not _LOGIN.fullmatch(user.login):
            raise GithubError("unexpected")
        return user.login

    async def search(self, kind: Kind, login: str, owner: str) -> tuple[list[GithubItem], bool]:
        """Open items in the repos of one owner, and whether that is all of them.

        One owner per query: how GitHub joins two `user:` qualifiers (and, or) depends on the
        search version. Raises NotReadable when the token may not search that owner.
        """
        found: dict[tuple[str, int], GithubItem] = {}
        complete = True
        query = f"is:open {_QUERIES[kind]}:{login} user:{owner}"
        for page in range(1, MAX_PAGES + 1):
            try:
                result = await self._get(
                    _Page,
                    "/search/issues",
                    q=query,
                    sort="updated",
                    order="desc",
                    per_page=PER_PAGE,
                    page=page,
                )
            except NotReadable as exc:
                if exc.status == 422:
                    raise
                raise GithubError("forbidden" if exc.status == 403 else "unexpected") from None
            complete = complete and not result.incomplete_results
            for raw in result.items:
                try:
                    item = _item(kind, owner, _Result.model_validate(raw))
                except ValidationError:
                    complete = False
                    continue
                if item is not None:
                    found[item.repo, item.number] = item
            if len(result.items) < PER_PAGE or page * PER_PAGE >= result.total_count:
                return list(found.values()), complete
        return list(found.values()), False

    async def ci(self, repo: str, number: int) -> Ci:
        """The state of a PR's last commit: its workflow runs, and the statuses other services
        set. Fine-grained tokens can't read the checks API, which would have both."""
        try:
            sha = (await self._get(_Pull, f"/repos/{repo}/pulls/{number}")).head.sha
            runs = await self._get(_Runs, f"/repos/{repo}/actions/runs", head_sha=sha, per_page=100)
            status = await self._get(_CombinedStatus, f"/repos/{repo}/commits/{sha}/status")
        except NotReadable:
            return "unknown"
        except GithubError as exc:  # one odd answer must not hide the rest
            if exc.kind != "unexpected":
                raise
            return "unknown"
        # A run has no conclusion while it is going.
        states = [_run_state(run.conclusion or "pending") for run in _latest(runs.workflow_runs)]
        if status.total_count > 0:  # without any, GitHub says "pending"
            states.append(_run_state(status.state))
        for state in ("failing", "pending", "unknown", "passing"):
            if state in states:
                return state
        return "none"


def _run_state(conclusion: str) -> Ci:
    if conclusion in _FAILING:
        return "failing"
    if conclusion in _PASSING:
        return "passing"
    return "pending" if conclusion == "pending" else "unknown"  # "stale", or one new to us


def _latest(runs: Iterable[_Run]) -> Iterable[_Run]:
    """The newest run of each workflow and event: an older failure no longer counts."""
    newest: dict[tuple[int, str], _Run] = {}
    for run in sorted(runs, key=lambda r: r.run_number):
        newest[run.workflow_id, run.event] = run
    return newest.values()


def _check(response: httpx.Response, body: bytes) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 401:
        raise GithubError("token_rejected")
    if status == 429 or (status == 403 and _is_rate_limit(response, body)):
        raise GithubError("rate_limited", response)
    if status >= 500:
        raise GithubError("unreachable")
    raise NotReadable(status)


def _is_rate_limit(response: httpx.Response, body: bytes) -> bool:
    headers = response.headers
    return (
        "retry-after" in headers
        or headers.get("x-ratelimit-remaining") == "0"
        or b"rate limit" in body.lower()
    )


def _item(kind: Kind, owner: str, result: _Result) -> GithubItem | None:
    """The result as a row, or None if it is not in a repo of `owner` or of another kind."""
    repo = _REPO_URL.fullmatch(result.repository_url)
    # GitHub was asked for this owner only. Checked again, because work repos must never show.
    if repo is None or repo[1].lower() != owner.lower() or set(repo[2]) == {"."}:
        return None
    if (result.pull_request is None) != (kind == "issue"):
        return None
    return GithubItem(
        kind=kind,
        repo=f"{repo[1]}/{repo[2]}",
        number=result.number,
        title=plain(result.title) or "(untitled)",
        author=plain(result.user.login) if result.user else "ghost",
        draft=result.draft,
        created_at=result.created_at,
        updated_at=result.updated_at,
    )


def header_time(value: str | None) -> float | None:
    """A whole number of seconds from a header, or None when it is not one."""
    if value is None or not re.fullmatch(r"[0-9]{1,15}", value):
        return None
    return float(value)


def wait_seconds(error: GithubError, now: datetime, limited: int) -> float:
    """How long to stay away after a rate limit: what GitHub says, else a minute, doubling."""
    if (after := header_time(error.headers.get("retry-after"))) is not None:
        return after
    if error.headers.get("x-ratelimit-remaining") == "0" and (
        reset := header_time(error.headers.get("x-ratelimit-reset"))
    ):
        return reset - now.timestamp()
    return min(60.0 * 2 ** min(limited, 10), 3600.0)
