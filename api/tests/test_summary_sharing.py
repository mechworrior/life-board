"""Concurrent requests share the one in-flight summary call per plugin."""

import asyncio
import logging
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest

from lifeboard.core import plugin_routes
from lifeboard.core.plugin import DateRange, Summary
from lifeboard.core.settings import get_settings
from lifeboard.main import create_app
from tests.clients import auth_client, auth_headers
from tests.fakes import FakePlugin


@pytest.fixture
def gate() -> Iterator[threading.Event]:
    event = threading.Event()
    yield event
    event.set()


def _until(check, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return check()


def _slow(seconds: float, calls: list[int]):
    async def slow(_: DateRange) -> Summary:
        calls.append(1)
        time.sleep(seconds)
        return Summary(metrics={"n": len(calls)})

    return slow


def _hold_until_joined(monkeypatch: pytest.MonkeyPatch, release: threading.Event, n: int) -> None:
    """Set `release` once n requests have each looked up their call.

    A handler that waits on `release` is then still running when every request has
    joined it, however slow the machine is: sharing is proved by the call count, not by
    a sleep that has to outlast the requests.
    """
    real = plugin_routes._acquire
    lock = threading.Lock()
    seen = 0

    def acquire(*args):
        nonlocal seen
        result = real(*args)
        with lock:
            seen += 1
            if seen >= n:
                release.set()
        return result

    monkeypatch.setattr(plugin_routes, "_acquire", acquire)


def _held(release: threading.Event, calls: list[int], fail: bool = False):
    async def held(_: DateRange) -> Summary:
        calls.append(1)
        n = len(calls)
        assert release.wait(30)
        if fail:
            raise RuntimeError("boom")
        return Summary(metrics={"n": n})

    return held


async def _gather(app, n: int) -> list[httpx.Response]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://t", headers=auth_headers()
    ) as client:
        return await asyncio.gather(*(client.get("/api/summaries") for _ in range(n)))


@pytest.mark.parametrize("n", [2, 50])
def test_concurrent_requests_on_one_loop_share_the_call(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event, n: int
) -> None:
    calls: list[int] = []
    _hold_until_joined(monkeypatch, gate, n)
    app = create_app([FakePlugin("aa", handler=_held(gate, calls))])
    responses = asyncio.run(_gather(app, n))
    results = [r.json()["results"]["aa"] for r in responses]
    assert [r["status"] for r in results] == ["ok"] * n
    assert {r["summary"]["metrics"]["n"] for r in results} == {1}
    assert len(calls) == 1


def test_concurrent_requests_across_loops_share_the_call(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    calls: list[int] = []
    _hold_until_joined(monkeypatch, gate, 8)
    app = create_app([FakePlugin("aa", handler=_held(gate, calls))])
    out: list[dict] = []

    def hit() -> None:
        out.append(auth_client(app).get("/api/summaries").json()["results"]["aa"])

    threads = [threading.Thread(target=hit) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert [r["status"] for r in out] == ["ok"] * 8
    assert len(calls) == 1


def test_sequential_requests_each_call_the_plugin() -> None:
    calls: list[int] = []
    client = auth_client(create_app([FakePlugin("aa", handler=_slow(0.05, calls))]))
    for _ in range(3):
        assert client.get("/api/summaries").json()["results"]["aa"]["status"] == "ok"
    assert len(calls) == 3


def test_request_for_another_range_runs_its_own_call(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    calls: list[int] = []
    _hold_until_joined(monkeypatch, gate, 3)
    plugin = FakePlugin("aa", handler=_held(gate, calls))
    app = create_app([plugin])
    week = {"start": "2026-01-01T00:00:00Z", "end": "2026-01-08T00:00:00Z"}

    async def run() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=auth_headers()
        ) as client:
            return await asyncio.gather(
                client.get("/api/summaries"),
                client.get("/api/summaries", params=week),
                client.get("/api/summaries", params=week),
            )

    responses = asyncio.run(run())
    assert [r.json()["results"]["aa"]["status"] for r in responses] == ["ok"] * 3
    assert len(calls) == 2
    assert [r.start.isoformat() for r in plugin.ranges].count("2026-01-01T00:00:00+00:00") == 1
    # The two week requests got the one week call's result; the default's is another call's.
    week_metrics = {r.json()["results"]["aa"]["summary"]["metrics"]["n"] for r in responses[1:]}
    default_metrics = responses[0].json()["results"]["aa"]["summary"]["metrics"]["n"]
    assert len(week_metrics) == 1
    assert week_metrics != {default_metrics}


def test_failure_of_another_ranges_call_does_not_fail_ours() -> None:
    week_start = "2026-01-01T00:00:00+00:00"
    week_running = threading.Event()

    async def fail_default(range: DateRange) -> Summary:
        # The week's call is still running when the default range's call fails, and ends
        # only after the failed call has been cleared and settled.
        if range.start.isoformat() == week_start:
            week_running.set()
            assert _until(
                lambda: plugin_routes.DEFAULT_RANGE not in plugin_routes._inflight.get("aa", {}), 30
            )
            return Summary(metrics={})
        assert week_running.wait(30)
        raise RuntimeError("boom")

    plugin = FakePlugin("aa", handler=fail_default)
    app = create_app([plugin])
    week = {"start": week_start, "end": "2026-01-08T00:00:00Z"}

    async def run() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=auth_headers()
        ) as client:
            return await asyncio.gather(
                client.get("/api/summaries"), client.get("/api/summaries", params=week)
            )

    default, weekly = asyncio.run(run())
    assert default.json()["results"]["aa"]["kind"] == "failed"
    assert weekly.json()["results"]["aa"]["status"] == "ok"
    assert sorted(r.start.isoformat() == week_start for r in plugin.ranges) == [False, True]


def test_waiters_get_a_bare_copy_of_the_error() -> None:
    # Nothing the plugin made (its exception, traceback, frames) reaches the event loop.
    plugin = FakePlugin("aa", fail=True)
    window = DateRange(start=datetime(2026, 1, 1, tzinfo=UTC), end=datetime(2026, 1, 2, tzinfo=UTC))
    call, started, _ = plugin_routes._acquire(plugin, (None, None), window, get_settings())
    assert started
    error = call.future.exception(timeout=3)
    assert type(error) is plugin_routes.PluginFailed
    assert error.args == ("RuntimeError",)
    assert error.__traceback__ is None
    assert error.__cause__ is None
    assert error.__context__ is None


def test_shared_failure_reaches_every_waiter(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    calls: list[int] = []
    _hold_until_joined(monkeypatch, gate, 3)
    app = create_app([FakePlugin("aa", handler=_held(gate, calls, fail=True))])
    responses = asyncio.run(_gather(app, 3))
    assert [r.json()["results"]["aa"]["kind"] for r in responses] == ["failed"] * 3
    assert len(calls) == 1


def test_joiner_of_a_hung_call_times_out_at_its_deadline(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    async def hang(_: DateRange) -> Summary:
        gate.wait()
        return Summary(metrics={})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 1.0)
    app = create_app([FakePlugin("aa", handler=hang)])

    async def staggered() -> tuple[list[str], float, float]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=auth_headers()
        ) as client:

            async def get() -> tuple[str, float]:
                response = await client.get("/api/summaries")
                return response.json()["results"]["aa"]["kind"], time.monotonic()

            first_started = time.monotonic()
            first = asyncio.create_task(get())
            await asyncio.sleep(0.3)
            [call] = plugin_routes._inflight["aa"].values()
            assert call.deadline() == call.started + 1.0  # SUMMARY_TIMEOUT_S, exactly
            second_started = time.monotonic()
            second = await get()
            first_kind, first_done = await first
            await asyncio.sleep(0.05)  # past the deadline, not on its edge
            third = await get()
            kinds = [first_kind, second[0], third[0]]
            # Both end at the call's deadline, not the joiner a full timeout after it joined.
            return kinds, second_started - first_started, abs(second[1] - first_done)

    kinds, stagger, gap = asyncio.run(staggered())
    # The joiner waits only for what is left of the call's deadline, then the call is overdue.
    assert kinds == ["timeout", "timeout", "busy"]
    assert gap < stagger / 2


def test_timeout_is_logged_once_per_call(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event, caplog: pytest.LogCaptureFixture
) -> None:
    async def hang(_: DateRange) -> Summary:
        gate.wait()
        return Summary(metrics={})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.6)
    caplog.set_level(logging.WARNING, logger="lifeboard")
    responses = asyncio.run(_gather(create_app([FakePlugin("aa", handler=hang)]), 10))
    assert [r.json()["results"]["aa"]["kind"] for r in responses] == ["timeout"] * 10
    assert [r.getMessage() for r in caplog.records] == ["summary timed out for plugin aa"]


def _ranges(n: int) -> list[dict[str, str]]:
    return [
        {"start": f"2026-01-{day:02d}T00:00:00Z", "end": "2026-02-01T00:00:00Z"}
        for day in range(1, n + 1)
    ]


async def _get_ranges(app, params: list[dict[str, str]]) -> list[str]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://t", headers=auth_headers()
    ) as client:
        responses = await asyncio.gather(*(client.get("/api/summaries", params=p) for p in params))
    results = [r.json()["results"]["aa"] for r in responses]
    return [r["status"] if r["status"] == "ok" else r["kind"] for r in results]


def test_two_ranges_run_concurrently(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    inside = threading.Barrier(2, timeout=20)

    async def meet(_: DateRange) -> Summary:
        calls.append(1)
        inside.wait()  # returns only while the other range's call is inside too
        return Summary(metrics={})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 30.0)
    app = create_app([FakePlugin("aa", handler=meet)])
    assert asyncio.run(_get_ranges(app, _ranges(2))) == ["ok", "ok"]
    assert len(calls) == 2


def test_third_range_waits_for_a_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    lock = threading.Lock()
    entered: list[str] = []
    running = 0
    most = 0

    async def handler(range: DateRange) -> Summary:
        nonlocal running, most
        with lock:
            entered.append(range.start.isoformat())
            running += 1
            most = max(most, running)
        try:
            assert release.wait(30)
        finally:
            with lock:
                running -= 1
        return Summary(metrics={})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 30.0)
    app = create_app([FakePlugin("aa", handler=handler)])
    three = _ranges(3)
    result: list[list[str]] = []
    # Same-range requests still share their call; the third range starts when one ends.
    runner = threading.Thread(
        target=lambda: result.append(
            asyncio.run(_get_ranges(app, [three[0], three[1], three[0], three[1], three[2]]))
        ),
        daemon=True,
    )
    runner.start()
    try:
        assert _until(lambda: len(entered) >= 2, 30)
        # The third range had every chance to start (a grace of up to 0.5 s, ended early the
        # moment it does) and has not: both slots are held.
        _until(lambda: len(entered) > 2, 0.5)
        assert len(entered) == 2
    finally:
        release.set()
        runner.join(30)
    assert result == [["ok"] * 5]
    assert len(entered) == 3
    assert most == 2  # the third started only after one of the first two ended


def test_many_ranges_of_a_quick_plugin_are_all_ok() -> None:
    app = create_app([FakePlugin("aa")])
    assert asyncio.run(_get_ranges(app, _ranges(4))) == ["ok"] * 4


def _two_hung_ranges(app, gate: threading.Event) -> list[threading.Thread]:
    def hit(params: dict[str, str]) -> None:
        auth_client(app).get("/api/summaries", params=params)

    threads = [threading.Thread(target=hit, args=(p,), daemon=True) for p in _ranges(2)]
    for t in threads:
        t.start()
    assert _until(lambda: len(plugin_routes._inflight.get("aa", {})) == 2, 30)
    return threads


def test_default_range_is_not_held_up_by_other_ranges(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    async def hang_unless_default(range: DateRange) -> Summary:
        if range.start.isoformat().startswith("2026-01-0"):
            gate.wait()
        return Summary(metrics={})

    # Long enough that nothing here can time out: only a held-up default shows as "busy".
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 20.0)
    app = create_app([FakePlugin("aa", handler=hang_unless_default)])
    _two_hung_ranges(app, gate)
    assert auth_client(app).get("/api/summaries").json()["results"]["aa"]["status"] == "ok"


def test_held_default_call_does_not_use_up_a_slot_of_the_others(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    both_inside = threading.Barrier(2, timeout=20)

    async def hang_default(range: DateRange) -> Summary:
        if range.start.isoformat().startswith("2026-01-0"):
            both_inside.wait()  # returns only while the other range's call is inside too
        else:
            gate.wait()
        return Summary(metrics={})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 30.0)
    app = create_app([FakePlugin("aa", handler=hang_default)])
    held = threading.Thread(target=lambda: auth_client(app).get("/api/summaries"), daemon=True)
    held.start()
    try:
        assert _until(
            lambda: plugin_routes.DEFAULT_RANGE in plugin_routes._inflight.get("aa", {}), 30
        )
        assert asyncio.run(_get_ranges(app, _ranges(2))) == ["ok", "ok"]
    finally:
        gate.set()
        held.join(30)


def test_range_over_the_cap_is_busy_at_its_deadline(
    monkeypatch: pytest.MonkeyPatch, gate: threading.Event
) -> None:
    async def hang(_: DateRange) -> Summary:
        gate.wait()
        return Summary(metrics={})

    # Busy comes at the deadline, not before it. Not waiting on past it is shown by the answer
    # coming at all: the two calls it waits for stay hung until the gate opens.
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.5)
    app = create_app([FakePlugin("aa", handler=hang)])
    _two_hung_ranges(app, gate)
    third = {"start": "2026-03-01T00:00:00Z", "end": "2026-04-01T00:00:00Z"}
    out: list[tuple[str, float]] = []

    def hit() -> None:
        started = time.monotonic()
        result = auth_client(app).get("/api/summaries", params=third).json()["results"]["aa"]
        out.append((result["kind"], time.monotonic() - started))

    request = threading.Thread(target=hit, daemon=True)
    request.start()
    request.join(60)
    assert [kind for kind, _ in out] == ["busy"]
    assert out[0][1] > 0.45


def test_cancelled_waiter_does_not_cancel_the_shared_call(gate: threading.Event) -> None:
    calls: list[int] = []
    app = create_app([FakePlugin("aa", handler=_held(gate, calls))])

    async def run() -> dict:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=auth_headers()
        ) as client:
            first = asyncio.create_task(client.get("/api/summaries"))
            while not calls:  # the call is running, held open by the gate
                await asyncio.sleep(0.01)
            second = asyncio.create_task(client.get("/api/summaries"))
            await asyncio.sleep(0.1)  # let the second join the call
            first.cancel()  # e.g. the client disconnected
            await asyncio.sleep(0.1)  # and let the cancellation reach the shared call
            gate.set()
            return (await second).json()["results"]["aa"]

    assert asyncio.run(run())["status"] == "ok"
    assert len(calls) == 1
