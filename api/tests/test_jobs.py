"""The job scheduler (core/jobs.py, ADR 0019), on a fake clock: no test waits for real time."""

import asyncio
import threading
from collections.abc import Awaitable, Callable

import pytest
from fastapi.testclient import TestClient

from lifeboard.core import jobs
from lifeboard.core.plugin import Job
from lifeboard.core.registry import PluginRegistryError, validate_plugins
from lifeboard.main import create_app
from tests.clients import BASE_URL, create_tables
from tests.fakes import FakePlugin

WAIT_S = 5  # only ever reached by a failing test


class FakeClock:
    """Stands in for asyncio.sleep: the first `turns` sleeps of each job return at once, later
    ones last until the job is cancelled. `slept` has every delay asked for, `idle` is set once
    a job is out of turns."""

    def __init__(self, turns: int) -> None:
        self.turns = turns
        self.slept: dict[str, list[float]] = {}
        self.idle = threading.Event()

    async def sleep(self, delay: float) -> None:
        slept = self.slept.setdefault(threading.current_thread().name, [])
        slept.append(delay)
        if len(slept) > self.turns:
            self.idle.set()
            await asyncio.Event().wait()


def _job(run: Callable[[], Awaitable[None]], name: str = "tick", **kwargs: float) -> Job:
    return Job(**{"name": name, "run": run, "interval": 60.0, "first_delay": 5.0, **kwargs})


def _plugin(*plugin_jobs: Job, id: str = "fake") -> FakePlugin:
    plugin = FakePlugin(id)
    plugin.jobs = list(plugin_jobs)
    return plugin


def _run(plugins: list, clock: FakeClock, until: threading.Event) -> None:
    async def main() -> None:
        async with jobs.run_jobs(plugins, sleep=clock.sleep):
            assert await asyncio.to_thread(until.wait, WAIT_S)

    asyncio.run(main())


def _job_threads() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("job-")]


def test_runs_after_the_first_delay_and_then_every_interval() -> None:
    clock, runs = FakeClock(turns=3), []

    async def run() -> None:
        runs.append(list(clock.slept["job-fake-tick"]))

    _run([_plugin(_job(run))], clock, clock.idle)
    assert runs == [[5.0], [5.0, 60.0], [5.0, 60.0, 60.0]]


def test_a_failing_run_is_logged_and_the_next_one_still_happens(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock, runs = FakeClock(turns=4), []
    errors = [RuntimeError("boom"), SystemExit(1), asyncio.CancelledError()]

    async def run() -> None:
        runs.append(1)
        if errors:
            raise errors.pop(0)

    _run([_plugin(_job(run))], clock, clock.idle)
    assert len(runs) == 4
    failures = [r for r in caplog.records if r.getMessage() == "fake tick failed"]
    assert [r.exc_info[0] for r in failures if r.exc_info] == [
        RuntimeError,
        SystemExit,
        asyncio.CancelledError,
    ]


def test_a_blocked_job_holds_up_neither_the_others_nor_the_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jobs, "STOP_TIMEOUT_S", 0.0)
    clock, release, stuck = FakeClock(turns=3), threading.Event(), threading.Event()
    stuck_runs, others = [], []

    async def block() -> None:
        stuck_runs.append(1)
        stuck.set()
        release.wait(WAIT_S)  # blocks its whole event loop

    async def other() -> None:
        assert stuck.wait(WAIT_S)
        others.append(1)

    try:
        # The app's own loop must still turn: _run awaits on it while the job blocks.
        _run([_plugin(_job(block, "stuck")), _plugin(_job(other), id="other")], clock, clock.idle)
        assert len(others) == 3
        assert len(stuck_runs) == 1  # no second run while the first is going
    finally:
        release.set()


def test_stopping_cancels_a_run_lets_it_clean_up_and_ends_the_threads() -> None:
    started, cleaned = threading.Event(), threading.Event()

    async def run() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    async def idle() -> None:
        pass

    _run([_plugin(_job(run), _job(idle, "idle"))], FakeClock(turns=1), started)
    assert cleaned.is_set()
    assert _job_threads() == []


def test_a_job_that_will_not_stop_does_not_hold_up_shutdown(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(jobs, "STOP_TIMEOUT_S", 0.0)
    started, release = threading.Event(), threading.Event()
    clock = FakeClock(turns=9)

    async def block() -> None:
        started.set()
        release.wait(WAIT_S)

    thread = None
    try:
        _run([_plugin(_job(block))], clock, started)
        thread = next(t for t in threading.enumerate() if t.name == "job-fake-tick")
        assert thread.daemon  # nor does it keep the process alive
        assert "job-fake-tick did not stop" in caplog.text
    finally:
        release.set()
    thread.join(WAIT_S)
    assert not thread.is_alive()
    assert clock.slept == {"job-fake-tick": [5.0]}  # the late run was the last one


def test_the_app_runs_the_jobs_of_its_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    clock, ran, threads = FakeClock(turns=1), threading.Event(), []
    monkeypatch.setattr(jobs, "SLEEP", clock.sleep)

    async def run() -> None:
        threads.append(threading.current_thread().name)
        ran.set()

    create_tables()
    with TestClient(create_app([_plugin(_job(run))]), base_url=BASE_URL):
        assert ran.wait(WAIT_S)
    assert threads == ["job-fake-tick"]
    assert _job_threads() == []


async def _noop() -> None:
    pass


def _sync() -> None:
    pass


@pytest.mark.parametrize(
    ("bad", "match"),
    [
        ([_job(_noop, "Bad name")], "snake_case"),
        ([_job(_noop), _job(_noop)], "duplicate job"),
        ([_job(_sync)], "async def"),
        ([_job(_noop, interval=0)], "interval"),
        ([_job(_noop, interval=float("nan"))], "interval"),
        ([_job(_noop, first_delay=-1)], "first_delay"),
    ],
)
def test_startup_refuses_a_bad_job(bad: list[Job], match: str) -> None:
    with pytest.raises(PluginRegistryError, match=match):
        validate_plugins([_plugin(*bad)])


def test_a_plugin_without_jobs_is_fine() -> None:
    validate_plugins([FakePlugin("plain")])
    clock = FakeClock(turns=0)

    async def main() -> None:
        async with jobs.run_jobs([FakePlugin("plain")], sleep=clock.sleep):
            assert _job_threads() == []

    asyncio.run(main())
