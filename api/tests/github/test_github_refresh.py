"""The refresh: what it asks GitHub, what it keeps, and what it does when GitHub won't answer."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlmodel import Session, select

from lifeboard.plugins.github import client as client_module
from lifeboard.plugins.github import refresh as refresh_module
from lifeboard.plugins.github.client import GithubClient
from lifeboard.plugins.github.models import GithubItem, GithubState
from tests.github.conftest import ME, NOW, TOKEN, FakeGithub, item, run

MINE = f"{ME}/garden"
TEAM = "mechworrior/life-board"


def _rows(session: Session) -> list[tuple[str, str, int]]:
    return sorted((i.kind, i.repo, i.number) for i in session.exec(select(GithubItem)))


def _state(session: Session) -> GithubState:
    return session.exec(select(GithubState)).one()


def _ci(session: Session) -> str | None:
    return session.exec(select(GithubItem.ci)).one()


def test_stores_prs_review_requests_and_assigned_issues(github, refresh, github_session) -> None:
    github.prs = [item(MINE, 1)]
    github.reviews = [item(TEAM, 2, user={"login": "friend"})]
    github.issues = [item(TEAM, 3, pr=False)]
    refresh()
    assert _rows(github_session) == [("issue", TEAM, 3), ("pr", MINE, 1), ("review", TEAM, 2)]
    state = _state(github_session)
    assert (state.login, state.refreshed_at, state.error, state.incomplete) == (
        ME, NOW, None, False,
    )  # fmt: skip
    review = github_session.get(GithubItem, ("review", TEAM, 2))
    assert (review.title, review.author) == ("Change 2", "friend")
    assert review.created_at == datetime(2026, 1, 3, tzinfo=UTC)


def test_only_reads_and_only_from_github(github, refresh) -> None:
    github.prs = [item(MINE, 1)]
    refresh()
    assert {c.method for c in github.calls} == {"GET"}
    assert {str(c.url.copy_with(path="/", query=None)) for c in github.calls} == {
        "https://api.github.com/"
    }
    assert {c.headers["authorization"] for c in github.calls} == {f"Bearer {TOKEN}"}


def test_every_search_names_exactly_one_personal_owner(github, refresh) -> None:
    refresh()
    assert sorted(github.searches()) == sorted(
        f"is:open {kind}:{ME} user:{owner}"
        for owner in ("mechworrior", ME)
        for kind in ("is:pr author", "is:pr review-requested", "is:issue assignee")
    )


def test_one_owner_when_the_token_is_mechworriors(github, refresh) -> None:
    github.login = "MechWorrior"
    refresh()
    assert len(github.searches()) == 3


@pytest.mark.parametrize(
    "url",
    [
        "https://api.github.com/repos/work-corp/secret",
        "https://api.github.com/repos/mechworrior-work/secret",
        "https://api.github.com/repos/work-corp/mechworrior",
        "https://api.github.com/repos/mechworrior/../work-corp",
        "https://api.github.com/repos/mechworrior/..",
        "https://api.github.com/repos/mechworrior/a?b",
        "",
        None,
    ],
)
def test_other_owners_never_get_in_even_if_github_returns_them(
    github, refresh, github_session, url
) -> None:
    for pile in (github.prs, github.reviews):
        pile.append(item("work-corp/secret", 1, repository_url=url))
    github.issues = [item("work-corp/secret", 2, pr=False, repository_url=url)]
    github.prs.append(item(MINE, 5))
    refresh()
    assert _rows(github_session) == [("pr", MINE, 5)]
    assert not any("work-corp/secret" in c.url.path for c in github.calls)


def test_a_refresh_replaces_what_is_gone(github, refresh, github_session) -> None:
    github.prs = [item(MINE, 1), item(MINE, 2)]
    refresh()
    github.prs = [item(MINE, 2, title="Renamed")]
    refresh(NOW + timedelta(minutes=10))
    assert _rows(github_session) == [("pr", MINE, 2)]
    assert github_session.exec(select(GithubItem.title)).one() == "Renamed"


def test_reads_every_page_and_stops_at_a_limit(
    github, refresh, github_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "PER_PAGE", 2)
    monkeypatch.setattr(client_module, "MAX_PAGES", 2)
    github.issues = [item(MINE, n, pr=False) for n in range(1, 4)]
    refresh()
    assert len(_rows(github_session)) == 3
    assert _state(github_session).incomplete is False
    github.issues = [item(MINE, n, pr=False) for n in range(1, 8)]
    refresh()
    assert len(_rows(github_session)) == 4
    assert _state(github_session).incomplete is True


@pytest.mark.parametrize(
    ("runs", "status", "ci"),
    [
        ([], None, "none"),
        ([run("success")], None, "passing"),
        ([run("skipped"), run("neutral", 2)], None, "passing"),
        ([run("success"), run("failure", 2)], None, "failing"),
        ([run("timed_out")], None, "failing"),
        ([run("startup_failure")], None, "failing"),
        ([run("cancelled")], None, "failing"),
        ([run("action_required")], None, "failing"),
        ([run("stale")], None, "unknown"),
        ([run("stale"), run("success", 2)], None, "unknown"),
        ([run("stale"), run(None, 2)], None, "pending"),
        ([run("stale"), run("failure", 2)], None, "failing"),
        ([run("success"), run(None, 2)], None, "pending"),
        ([run("failure"), run(None, 2)], None, "failing"),
        ([run("failure", number=1), run("success", number=2)], None, "passing"),
        ([run("success", number=2), run("failure", number=1)], None, "passing"),
        ([run("success"), run("failure", event="push")], None, "failing"),
        ([], "success", "passing"),
        ([], "pending", "pending"),
        ([run("success")], "failure", "failing"),
    ],
)
def test_ci_state(github, refresh, github_session, runs, status, ci) -> None:
    github.prs = [item(MINE, 7)]
    github.runs = {f"{MINE}#7": runs}
    github.statuses = {f"{MINE}#7": status} if status else {}
    refresh()
    assert _ci(github_session) == ci


@pytest.mark.parametrize("code", [403, 404, 301])
def test_ci_is_unknown_without_the_permission(github, refresh, github_session, code) -> None:
    github.prs = [item(MINE, 7)]
    github.answers[f"/repos/{MINE}/actions/runs"] = httpx.Response(code, json={"message": "no"})
    refresh()
    assert _ci(github_session) == "unknown"
    assert _state(github_session).error is None


def test_ci_is_asked_for_the_first_prs_only(
    github, refresh, github_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(refresh_module, "MAX_CI", 1)
    github.prs = [item(MINE, 1), item(MINE, 2, updated_at="2026-01-10T00:00:00Z")]
    refresh()
    ci = {i.number: i.ci for i in github_session.exec(select(GithubItem))}
    assert ci == {1: "unknown", 2: "none"}  # the most recently updated one is checked


def _broken_gzip() -> httpx.Response:
    headers = {"content-encoding": "gzip"}
    return httpx.Response(200, headers=headers, stream=httpx.ByteStream(b"no"))


RATE = {"message": "You have exceeded a secondary rate limit."}


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401, json={"message": "Bad credentials"}), "token_rejected"),
        (httpx.Response(403, json={"message": "Resource not accessible"}), "forbidden"),
        (httpx.Response(500), "unreachable"),
        (httpx.Response(503, text="<html>"), "unreachable"),
        (httpx.ConnectError("no route"), "unreachable"),
        (httpx.ReadTimeout("slow"), "unreachable"),
        (httpx.Response(429), "rate_limited"),
        (httpx.Response(403, json=RATE), "rate_limited"),
        (httpx.Response(200, text="not json"), "unexpected"),
        (httpx.Response(200, text="[" * 100_000), "unexpected"),
        (httpx.Response(200, json=[]), "unexpected"),
        (httpx.Response(200, json={"items": "x"}), "unexpected"),
        (httpx.Response(302, headers={"location": "https://evil.example/"}), "unexpected"),
        (_broken_gzip, "unexpected"),
    ],
)
@pytest.mark.parametrize("path", ["/user", "/search/issues"])
def test_a_failed_refresh_keeps_the_last_good_data(
    github, refresh, github_session, path, answer, error
) -> None:
    github.prs = [item(MINE, 1)]
    refresh()
    github.answers[path] = answer
    refresh(NOW + timedelta(minutes=10))
    state = _state(github_session)
    assert (state.error, state.refreshed_at) == (error, NOW)
    assert _rows(github_session) == [("pr", MINE, 1)]
    del github.answers[path]
    refresh(NOW + timedelta(days=1))
    assert _state(github_session).error is None
    assert _state(github_session).refreshed_at == NOW + timedelta(days=1)


def test_github_going_away_during_the_ci_checks_fails_the_refresh(
    github, refresh, github_session
) -> None:
    github.prs = [item(MINE, 1)]
    github.runs = {f"{MINE}#1": [run("failure")]}
    refresh()
    github.answers[f"/repos/{MINE}/pulls/1"] = httpx.Response(502)
    refresh(NOW + timedelta(minutes=10))
    assert _state(github_session).error == "unreachable"
    assert _ci(github_session) == "failing"  # still the last one known


def test_a_huge_answer_is_dropped(
    github, refresh, github_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "MAX_BYTES", 2000)
    github.prs = [item(MINE, 1, body="x" * 3000)]
    refresh()
    assert _state(github_session).error == "unexpected"


OWNERS = ["mechworrior", ME]
EVERY = [("issue", MINE, 3), ("pr", MINE, 1), ("review", TEAM, 2)]


@pytest.fixture
def stored(github, refresh, github_session) -> None:
    """One row of each kind is in the database; GitHub's next answers find nothing."""
    github.prs = [item(MINE, 1)]
    github.reviews = [item(TEAM, 2)]
    github.issues = [item(MINE, 3, pr=False)]
    github.runs = {f"{MINE}#1": [run("failure")]}
    refresh()
    assert _rows(github_session) == EVERY
    github.prs, github.reviews, github.issues = [], [], []


def test_an_owner_the_token_cannot_search_is_named_and_the_other_still_works(
    github, refresh, github_session
) -> None:
    github.prs = [item(MINE, 1)]
    github.refused = {"user:mechworrior"}
    refresh()
    state = _state(github_session)
    assert (state.error, state.unreadable_owners, state.refreshed_at) == (
        None, ["mechworrior"], NOW,
    )  # fmt: skip
    assert _rows(github_session) == [("pr", MINE, 1)]


@pytest.mark.parametrize("which", ["is:pr author", "is:issue assignee"])  # first and last
def test_one_search_cut_short_makes_the_refresh_incomplete(
    github, refresh, github_session, which
) -> None:
    owner = "mechworrior" if which == "is:pr author" else ME
    github.cut_short = {f"{which}:{ME} user:{owner}"}
    refresh()
    assert _state(github_session).incomplete is True
    github.cut_short = set()
    refresh(NOW + timedelta(minutes=10))
    assert _state(github_session).incomplete is False


def test_a_first_page_cut_short_makes_the_search_incomplete(
    github, refresh, github_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "PER_PAGE", 1)
    github.prs = [item(MINE, 1), item(MINE, 2)]
    handle = github.handle

    def first_page(request: httpx.Request) -> httpx.Response:
        github.cut_short = {"is:pr author"} if request.url.params.get("page") == "1" else set()
        return handle(request)

    monkeypatch.setattr(github, "handle", first_page)
    refresh()
    assert len(_rows(github_session)) == 2
    assert _state(github_session).incomplete is True


def test_a_row_stays_until_a_complete_search_misses_it(
    stored, github, refresh, github_session
) -> None:
    github.cut_short = {"is:pr review-requested"}
    refresh(NOW + timedelta(minutes=10))
    # The other searches were complete, so what they miss is closed.
    assert _rows(github_session) == [("review", TEAM, 2)]
    github.cut_short = set()
    refresh(NOW + timedelta(minutes=20))
    assert _rows(github_session) == []


def test_a_cut_short_search_still_adds_and_updates(stored, github, refresh, github_session) -> None:
    github.cut_short = {"is:pr author"}
    github.prs = [item(MINE, 9)]
    refresh(NOW + timedelta(minutes=10))
    assert _rows(github_session) == [("pr", MINE, 1), ("pr", MINE, 9)]
    assert github_session.get(GithubItem, ("pr", MINE, 1)).ci == "failing"  # the last one known
    github.prs = [item(MINE, 1, title="Renamed")]
    refresh(NOW + timedelta(minutes=20))
    assert github_session.get(GithubItem, ("pr", MINE, 1)).title == "Renamed"


def test_rows_of_a_refused_owner_stay(stored, github, refresh, github_session) -> None:
    github.refused = {"user:mechworrior"}
    refresh(NOW + timedelta(minutes=10))
    assert _rows(github_session) == [("review", TEAM, 2)]


def test_when_every_owner_is_refused_nothing_was_refreshed(
    stored, github, refresh, github_session
) -> None:
    github.refused = {"user:"}
    refresh(NOW + timedelta(minutes=10))
    state = _state(github_session)
    assert state.unreadable_owners == OWNERS
    assert (state.error, state.refreshed_at) == ("forbidden", NOW)
    assert _rows(github_session) == EVERY


def test_rows_of_another_account_do_not_stay(stored, github, refresh, github_session) -> None:
    github.login = "someone-else"
    github.refused = {"user:"}
    refresh(NOW + timedelta(minutes=10))
    assert _rows(github_session) == []
    assert _state(github_session).refreshed_at is None


def test_asks_for_the_newest_first(github, refresh) -> None:
    refresh()
    params = [c.url.params for c in github.calls if c.url.path == "/search/issues"]
    assert {(p["sort"], p["order"]) for p in params} == {("updated", "desc")}


@pytest.mark.parametrize("headers", [{"retry-after": "60"}, {"x-ratelimit-remaining": "0"}])
def test_either_header_alone_marks_a_rate_limit(github, refresh, github_session, headers) -> None:
    github.answers["/user"] = httpx.Response(403, headers=headers, json={"message": "no"})
    refresh()
    assert _state(github_session).error == "rate_limited"


def test_the_whole_refresh_has_a_time_limit(
    stored, github_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Stuck(GithubClient):
        def __init__(self) -> None:
            pass

        async def login(self) -> str:
            await asyncio.Event().wait()
            raise AssertionError

    async def main() -> None:
        async with asyncio.timeout(5):  # only ever reached by a failing test
            await refresh_module.refresh(github_session, Stuck(), NOW + timedelta(minutes=10))

    monkeypatch.setattr(refresh_module, "REFRESH_TIMEOUT_S", 0)
    asyncio.run(main())
    assert _state(github_session).error == "unreachable"
    assert _state(github_session).refreshed_at == NOW
    assert _rows(github_session) == EVERY


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("pulls/1", {"head": {"sha": "main"}}),
        ("pulls/1", {"head": {"sha": "../" * 20}}),
        ("pulls/1", {"head": {"sha": "a" * 40 + "/x"}}),
        ("actions/runs", {"workflow_runs": "x"}),
        (f"commits/{1:040x}/status", []),
    ],
)
def test_one_odd_ci_answer_is_unknown_and_the_rest_still_works(
    github, refresh, github_session, path, answer
) -> None:
    github.prs = [item(TEAM, 1), item(MINE, 2)]
    github.runs = {f"{MINE}#2": [run("success")]}
    github.answers[f"/repos/{TEAM}/{path}"] = httpx.Response(200, json=answer)
    refresh()
    assert {i.number: i.ci for i in github_session.exec(select(GithubItem))} == {
        1: "unknown",
        2: "passing",
    }
    assert _state(github_session).error is None
    asked = [c for c in github.calls if c.url.path.startswith(f"/repos/{TEAM}/")]
    assert len(asked) == {"pulls/1": 1, "actions/runs": 2}.get(path, 3)  # no odd SHA is sent


@pytest.mark.parametrize("login", ["", "a b", f"{ME} user:work-corp", "a" * 101, "a/b"])
def test_an_odd_login_never_reaches_a_search(github, refresh, github_session, login) -> None:
    github.login = login
    refresh()
    assert _state(github_session).error == "unexpected"
    assert github.searches() == []


@pytest.mark.parametrize("field", ["created_at", "updated_at"])
@pytest.mark.parametrize("date", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-12:00"])
def test_a_date_outside_the_calendar_in_utc_skips_the_item(
    github, refresh, github_session, field, date
) -> None:
    github.issues = [item(MINE, 1, pr=False, **{field: date}), item(MINE, 2, pr=False)]
    refresh()
    assert _rows(github_session) == [("issue", MINE, 2)]
    assert _state(github_session).incomplete is True


@pytest.mark.parametrize(
    ("headers", "wait"),
    [
        ({"retry-after": "1800"}, timedelta(minutes=30)),
        (
            {
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": str(int((NOW + timedelta(minutes=40)).timestamp())),
            },
            timedelta(minutes=40),
        ),
        ({}, timedelta(minutes=1)),
        ({"retry-after": "soon"}, timedelta(minutes=1)),
        ({"retry-after": "9" * 5000}, timedelta(minutes=1)),
        ({"retry-after": "-5"}, timedelta(minutes=1)),
        ({"retry-after": "99999999999"}, timedelta(days=1)),
    ],
)
def test_a_rate_limit_is_waited_out(github, refresh, github_session, headers, wait) -> None:
    github.answers["/user"] = httpx.Response(403, headers=headers, json=RATE)
    refresh()
    assert _state(github_session).retry_at == NOW + wait
    asked = len(github.calls)
    github.answers.clear()
    refresh(NOW + wait - timedelta(seconds=1))
    assert len(github.calls) == asked  # not a single request before then
    refresh(NOW + wait)
    assert _state(github_session).error is None
    assert _state(github_session).retry_at is None


def test_repeated_limits_without_a_header_wait_longer(github, refresh, github_session) -> None:
    github.answers["/user"] = httpx.Response(429)
    now, waits = NOW, []
    for _ in range(9):
        refresh(now)
        retry_at = _state(github_session).retry_at
        waits.append((retry_at - now).total_seconds() / 60)
        now = retry_at
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]


def test_titles_are_plain_text_and_broken_results_are_skipped(
    github, refresh, github_session
) -> None:
    github.issues = [
        item(MINE, 1, pr=False, title="a\x00b\u202e\u3000 c\n" + "x" * 1000),
        item(MINE, 2, pr=False, title=None),
        item(MINE, 3, pr=False, created_at="yesterday"),
        item(MINE, 4, pr=False, user=None, title="<b>hi</b>"),
        item(MINE, -5, pr=False),
        "what",
        item(MINE, 6, pr=True),  # a PR among the issues
    ]
    github.answers.clear()
    refresh()
    found = {i.number: i for i in github_session.exec(select(GithubItem))}
    assert sorted(found) == [1, 4]
    assert found[1].title.startswith("ab c x") and len(found[1].title) == 300
    assert (found[4].title, found[4].author) == ("<b>hi</b>", "ghost")
    assert _state(github_session).incomplete is True


def test_a_lone_surrogate_in_a_title_is_dropped(github, refresh, github_session) -> None:
    github.answers["/search/issues"] = httpx.Response(
        200,
        content=b'{"total_count":1,"incomplete_results":false,"items":[{"number":1,"title":"a\\ud800b",'
        b'"repository_url":"https://api.github.com/repos/mechworrior/x","user":{"login":"a"},'
        b'"created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}]}',
    )
    refresh()
    assert github_session.exec(select(GithubItem.title)).one() == "ab"


# The job.


def _job(monkeypatch: pytest.MonkeyPatch, github: FakeGithub) -> None:
    real = refresh_module.new_http_client
    transport = httpx.MockTransport(github.handle)
    monkeypatch.setattr(refresh_module, "new_http_client", lambda token: real(token, transport))
    asyncio.run(refresh_module.run())


def test_the_job_refreshes(github, github_session, monkeypatch) -> None:
    github.prs = [item(MINE, 1)]
    _job(monkeypatch, github)
    assert _rows(github_session) == [("pr", MINE, 1)]
    assert abs(_state(github_session).refreshed_at - datetime.now(UTC)) < timedelta(minutes=1)


@pytest.mark.parametrize("token", ["", "   "])
def test_the_job_does_nothing_without_a_token(
    github, github_session, monkeypatch: pytest.MonkeyPatch, token: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", token)
    refresh_module.get_settings.cache_clear()
    _job(monkeypatch, github)
    assert github.calls == []
    assert github_session.exec(select(GithubState)).all() == []


@pytest.mark.parametrize("token", ["two words", "line\nbreak", "tokén"])
def test_a_token_no_header_can_carry_is_rejected_without_asking(
    github, github_session, monkeypatch, caplog, token
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", token)
    refresh_module.get_settings.cache_clear()
    with caplog.at_level(logging.DEBUG):
        _job(monkeypatch, github)
    assert github.calls == []
    assert _state(github_session).error == "token_rejected"
    assert token not in caplog.text


def test_the_job_gives_up_on_a_github_that_never_answers(
    github_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError

    real = refresh_module.new_http_client
    monkeypatch.setattr(
        refresh_module, "new_http_client", lambda token: real(token, httpx.MockTransport(hang))
    )
    monkeypatch.setattr(client_module, "REQUEST_TIMEOUT_S", 0)
    asyncio.run(refresh_module.run())
    assert _state(github_session).error == "unreachable"


def test_the_token_is_nowhere(
    github, refresh, github_session, data_dir, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        refresh()
        for answer in (401, 403, 429, 500):
            github.answers["/user"] = httpx.Response(answer, text=f"echo {TOKEN}")
            refresh(NOW + timedelta(days=answer))
    github_session.close()
    assert caplog.text and TOKEN not in caplog.text
    assert TOKEN not in repr(refresh_module.get_settings())
    for file in data_dir.glob("lifeboard.db*"):
        assert TOKEN.encode() not in file.read_bytes()
