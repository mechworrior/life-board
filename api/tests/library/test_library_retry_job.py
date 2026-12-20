import asyncio
import logging
import threading

import pytest
from fastapi.testclient import TestClient

from lifeboard.core import jobs
from lifeboard.main import create_app
from lifeboard.plugins.library import plugin, retry_job

DAY = 24 * 60 * 60.0


class FakeClock:
    """The delays the job asked for; after `turns` of them it waits until the app stops."""

    def __init__(self, turns: int) -> None:
        self.turns = turns
        self.slept: list[float] = []
        self.idle = threading.Event()

    async def sleep(self, delay: float) -> None:
        self.slept.append(delay)
        if len(self.slept) > self.turns:
            self.idle.set()
            await asyncio.Event().wait()


def _run_app(monkeypatch: pytest.MonkeyPatch, turns: int) -> FakeClock:
    clock = FakeClock(turns)
    monkeypatch.setattr(jobs, "SLEEP", clock.sleep)
    with TestClient(create_app([plugin])):
        assert clock.idle.wait(5)
    return clock


def test_runs_five_minutes_after_the_start_and_then_daily(
    library_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs: list[int] = []

    async def fake(session, client) -> int:
        runs.append(1)
        return 0

    monkeypatch.setattr(retry_job, "retry_pending", fake)
    clock = _run_app(monkeypatch, turns=2)
    assert clock.slept == [5 * 60.0, DAY, DAY]
    assert len(runs) == 2


def test_failing_run_is_logged_and_next_run_happens(
    library_session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runs: list[int] = []

    async def flaky(session, client) -> int:
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("boom")
        return 3

    monkeypatch.setattr(retry_job, "retry_pending", flaky)
    with caplog.at_level(logging.INFO, logger="lifeboard"):
        _run_app(monkeypatch, turns=2)
    failures = [r for r in caplog.records if r.getMessage() == "library retry failed"]
    assert len(failures) == 1 and failures[0].exc_info is not None
    assert "library retry resolved 3 pending lookups" in [r.getMessage() for r in caplog.records]


def test_nothing_runs_before_the_first_delay(
    library_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs: list[int] = []

    async def fake(session, client) -> int:
        runs.append(1)
        return 0

    monkeypatch.setattr(retry_job, "retry_pending", fake)
    clock = _run_app(monkeypatch, turns=0)
    assert clock.slept == [5 * 60.0]
    assert runs == []
