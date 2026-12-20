"""What the app serves from the stored data: the page's route, summary() and the agent's view."""

import json
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from lifeboard.core.settings import get_settings
from lifeboard.main import create_app
from tests.clients import anon_client, auth_client
from tests.github.conftest import ME, NOW, item, run
from tests.mcp_client import call, error_text, mcp_client

MINE = f"{ME}/garden"
TEAM = "mechworrior/life-board"


def _overview() -> dict[str, Any]:
    response = auth_client(create_app()).get("/api/github/overview")
    assert response.status_code == 200
    return response.json()


def _summary() -> dict[str, Any]:
    result = auth_client(create_app()).get("/api/summaries").json()["results"]["github"]
    assert result["status"] == "ok"
    return result["summary"]


def _no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN")
    get_settings.cache_clear()


@pytest.fixture
def filled(github, refresh) -> None:
    github.prs = [
        item(MINE, 1, title="Broken", updated_at="2026-01-08T00:00:00Z"),
        item(TEAM, 2, title="Fine", draft=True),
    ]
    github.runs = {f"{MINE}#1": [run("failure")], f"{TEAM}#2": [run("success")]}
    github.reviews = [item(TEAM, 3, title="Look at me", user={"login": "friend"})]
    github.issues = [item(TEAM, 4, pr=False, title="Fix the door")]
    refresh()


def test_needs_a_session(github_session) -> None:
    assert anon_client(create_app()).get("/api/github/overview").status_code == 401


def test_overview_lists_everything_with_github_links(filled) -> None:
    body = _overview()
    assert (body["status"], body["login"], body["refreshed_at"]) == (
        "ok", ME, "2026-01-10T12:00:00Z",
    )  # fmt: skip
    assert [(p["title"], p["ci"], p["draft"]) for p in body["pull_requests"]] == [
        ("Fine", "passing", True),
        ("Broken", "failing", False),
    ]
    assert body["pull_requests"][1]["url"] == f"https://github.com/{MINE}/pull/1"
    assert body["review_requests"][0]["url"] == f"https://github.com/{TEAM}/pull/3"
    assert body["review_requests"][0]["author"] == "friend"
    assert body["assigned_issues"][0]["url"] == f"https://github.com/{TEAM}/issues/4"


def test_links_ignore_what_github_sent(github, refresh) -> None:
    github.prs = [item(MINE, 1, html_url="javascript:alert(1)")]
    refresh()
    assert _overview()["pull_requests"][0]["url"] == f"https://github.com/{MINE}/pull/1"


def test_summary_counts_and_attention(filled) -> None:
    summary = _summary()
    assert summary["metrics"] == {
        "status": "ok",
        "error": None,
        "refreshed_at": "2026-01-10T12:00:00+00:00",
        "incomplete": False,
        "unreadable_owners": [],
        "open_prs": 2,
        "failing_prs": 1,
        "review_requests": 1,
        "assigned_issues": 1,
    }
    assert [(a["id"], a["title"], a["detail"], a["action"]) for a in summary["attention"]] == [
        (f"github-review-{TEAM}#3", "Review PR #3: Look at me", TEAM, "open"),
        (f"github-ci-{MINE}#1", "CI failing on PR #1: Broken", MINE, "open"),
    ]


def test_without_a_token_it_says_so_and_shows_no_old_data(filled, monkeypatch) -> None:
    _no_token(monkeypatch)
    body = _overview()
    assert body["status"] == "not_configured"
    assert body["pull_requests"] == body["review_requests"] == body["assigned_issues"] == []
    summary = _summary()
    assert summary["metrics"]["status"] == "not_configured"
    assert summary["metrics"]["open_prs"] is None
    assert summary["attention"] == []


def test_before_the_first_refresh_counts_are_unknown(github_session) -> None:
    assert _overview()["status"] == "waiting"
    assert _summary()["metrics"]["assigned_issues"] is None


def test_a_token_that_never_worked(github, refresh) -> None:
    github.answers["/user"] = httpx.Response(401, json={"message": "Bad credentials"})
    refresh()
    body = _overview()
    assert (body["status"], body["error"], body["refreshed_at"]) == (
        "error",
        "token_rejected",
        None,
    )
    assert _summary()["metrics"]["open_prs"] is None


def test_an_expired_token_keeps_the_old_data_and_its_age(filled, github, refresh) -> None:
    github.answers["/user"] = httpx.Response(401, json={"message": "Bad credentials"})
    refresh(NOW + timedelta(days=2))
    body = _overview()
    assert (body["status"], body["error"], body["refreshed_at"]) == (
        "error", "token_rejected", "2026-01-10T12:00:00Z",
    )  # fmt: skip
    assert len(body["pull_requests"]) == 2
    summary = _summary()
    assert summary["metrics"]["open_prs"] == 2
    assert [a["id"] for a in summary["attention"]] == [
        "github-token", f"github-review-{TEAM}#3", f"github-ci-{MINE}#1",
    ]  # fmt: skip


BAD_TOKEN = httpx.Response(401, json={"message": "Bad credentials"})
NO_ACCESS = httpx.Response(403, json={"message": "Resource not accessible"})


def _token_items() -> list[str]:
    return [a["title"] for a in _summary()["attention"] if a["id"] == "github-token"]


@pytest.mark.parametrize(
    ("answer", "title"),
    [
        (BAD_TOKEN, "GitHub refused the token"),
        (NO_ACCESS, "The GitHub token lacks a permission"),
    ],
)
@pytest.mark.parametrize("path", ["/user", "/search/issues"])
def test_a_refused_token_needs_attention_until_a_refresh_works(
    github, refresh, path, answer, title
) -> None:
    refresh()
    assert _token_items() == []
    github.answers[path] = answer
    refresh(NOW + timedelta(minutes=10))
    assert _token_items() == [title]
    [item] = _summary()["attention"]
    assert (item["action"], item["due"]) == ("open", None)
    assert "docs/OPERATIONS.md" in item["detail"]
    # GitHub being away, or asking us to wait, does not make the token good again.
    github.answers[path] = httpx.ConnectError("no route")
    refresh(NOW + timedelta(minutes=20))
    assert _token_items() == [title]
    github.answers[path] = httpx.Response(429)
    refresh(NOW + timedelta(minutes=30))
    assert _token_items() == [title]
    del github.answers[path]
    refresh(NOW + timedelta(minutes=31))
    assert _token_items() == []


def test_the_newest_reason_the_token_is_refused_counts(github, refresh) -> None:
    for answer, title in (
        (NO_ACCESS, "The GitHub token lacks a permission"),
        (BAD_TOKEN, "GitHub refused the token"),
    ):
        github.answers["/user"] = answer
        refresh()
        assert _token_items() == [title]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError("no route"),
        httpx.ReadTimeout("slow"),
        httpx.Response(503),
        httpx.Response(429),
        httpx.Response(403, headers={"retry-after": "60"}),
        httpx.Response(200, text="not json"),
    ],
)
def test_a_passing_problem_needs_no_attention(github, refresh, answer) -> None:
    github.answers["/user"] = answer
    refresh()
    assert _summary()["metrics"]["status"] == "error"
    assert _summary()["attention"] == []


def test_a_refused_token_that_was_taken_away_needs_no_attention(
    github, refresh, monkeypatch
) -> None:
    github.answers["/user"] = BAD_TOKEN
    refresh()
    assert _token_items() == ["GitHub refused the token"]
    _no_token(monkeypatch)
    assert _summary()["attention"] == []


def test_an_unknown_ci_state_is_not_a_failure(github, refresh) -> None:
    github.prs = [item(MINE, 1)]
    github.answers[f"/repos/{MINE}/actions/runs"] = httpx.Response(404)
    refresh()
    summary = _summary()
    assert _overview()["pull_requests"][0]["ci"] == "unknown"
    assert (summary["metrics"]["failing_prs"], summary["attention"]) == (0, [])


def test_the_summary_says_when_it_is_incomplete_and_keeps_what_it_knew(
    filled, github, refresh
) -> None:
    github.cut_short = {"is:"}
    github.prs, github.reviews, github.issues = [], [], []
    refresh(NOW + timedelta(minutes=10))
    summary = _summary()
    assert summary["metrics"]["incomplete"] is True
    assert summary["metrics"]["review_requests"] == 1
    assert len(summary["attention"]) == 2


def test_counts_are_unknown_when_no_owner_could_be_read(filled, github, refresh) -> None:
    github.refused = {"user:mechworrior"}
    refresh(NOW + timedelta(minutes=10))
    metrics = _summary()["metrics"]
    assert (metrics["status"], metrics["unreadable_owners"]) == ("ok", ["mechworrior"])
    assert metrics["open_prs"] == 2
    assert _token_items() == []  # the refresh worked for the other owner
    github.refused = {"user:"}
    refresh(NOW + timedelta(minutes=20))
    metrics = _summary()["metrics"]
    assert (metrics["status"], metrics["error"]) == ("error", "forbidden")
    assert metrics["unreadable_owners"] == ["mechworrior", ME]
    counts = ("open_prs", "failing_prs", "review_requests", "assigned_issues")
    assert [metrics[c] for c in counts] == [None] * 4
    assert _token_items() == ["The GitHub token lacks a permission"]
    assert len(_summary()["attention"]) == 3  # what was known before is still shown


def test_the_app_starts_and_answers_with_a_hopeless_token(github_session, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "not a tokén")
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        assert client.get("/api/health").status_code == 200


# The agent.


def _entries(client: TestClient, **arguments: Any) -> dict[str, Any]:
    return call(client, "get_entries", {"plugin": "github", **arguments})


def test_the_agent_pages_through_open_items(filled) -> None:
    with mcp_client(create_app()) as client:
        everything = _entries(client)["structuredContent"]["entries"]
        assert [e["id"] for e in everything] == [
            f"assigned_issue:{TEAM}#4",
            f"review_request:{TEAM}#3",
            f"pull_request:{TEAM}#2",
            f"pull_request:{MINE}#1",
        ]
        assert everything[3]["data"] == {
            "kind": "pull_request",
            "url": f"https://github.com/{MINE}/pull/1",
            "author": ME,
            "draft": False,
            "ci": "failing",
            "updated_at": "2026-01-08T00:00:00+00:00",
            "as_of": "2026-01-10T12:00:00+00:00",
            "list_incomplete": False,
        }
        seen, cursor = [], None
        while True:
            page = _entries(client, limit=1, **({"cursor": cursor} if cursor else {}))
            seen += page["structuredContent"]["entries"]
            cursor = page["structuredContent"]["next_cursor"]
            if cursor is None:
                break
        assert seen == everything


@pytest.mark.parametrize(
    ("arguments", "numbers"),
    [
        ({"q": "DOOR"}, [4]),
        ({"q": "garden"}, [1]),
        ({"q": "nothing like it"}, []),
        ({"start": "2026-01-04T00:00:00Z"}, [4, 3]),
        ({"end": "2026-01-03T00:00:00Z"}, [2, 1]),
    ],
)
def test_the_agent_can_search_and_filter(filled, arguments, numbers) -> None:
    with mcp_client(create_app()) as client:
        found = _entries(client, **arguments)["structuredContent"]["entries"]
    assert [int(e["id"].rpartition("#")[2]) for e in found] == numbers


def test_the_agent_is_told_why_there_is_nothing(github_session, monkeypatch) -> None:
    with mcp_client(create_app()) as client:
        assert "Nothing has been read from GitHub yet" in error_text(_entries(client))
    _no_token(monkeypatch)
    with mcp_client(create_app()) as client:
        assert "GITHUB_TOKEN is not set" in error_text(_entries(client))


@pytest.mark.parametrize(
    ("cut_short", "refused", "why"),
    [
        ({"is:pr"}, set(), "GitHub did not send everything"),
        (set(), {"user:mechworrior"}, "cannot read the repos of mechworrior"),
    ],
)
def test_the_agent_hears_of_an_incomplete_list(github, refresh, cut_short, refused, why) -> None:
    github.cut_short, github.refused = cut_short, refused
    refresh()
    with mcp_client(create_app()) as client:
        assert why in error_text(_entries(client))
    github.prs = [item(MINE, 1)]
    refresh(NOW + timedelta(minutes=10))
    with mcp_client(create_app()) as client:
        [entry] = _entries(client)["structuredContent"]["entries"]
        assert entry["data"]["list_incomplete"] is True
        assert why in error_text(_entries(client, q="nothing like it"))


def test_no_answer_holds_the_token(filled) -> None:
    token = get_settings().github_token
    assert token
    with mcp_client(create_app()) as client:
        agent = json.dumps([_entries(client), call(client, "get_summary")])
    assert token not in agent + json.dumps([_overview(), _summary()])
