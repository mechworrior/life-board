import logging
import time

import pytest
from fastapi.testclient import TestClient

from lifeboard.main import create_app
from lifeboard.plugins.library import retry_job


def _wait_for(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def fast_delays(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retry_job, "RETRY_FIRST_DELAY", 0.01)
    monkeypatch.setattr(retry_job, "RETRY_INTERVAL", 0.01)


def test_router_lifespan_runs_retry_and_cancels_on_exit(
    library_session, fast_delays, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[object] = []

    async def fake(session, client) -> int:
        calls.append(client)
        return 0

    monkeypatch.setattr(retry_job, "retry_pending", fake)
    with TestClient(create_app()):
        assert _wait_for(lambda: len(calls) >= 2)
    stopped = len(calls)
    time.sleep(0.1)
    assert len(calls) == stopped


def test_failing_run_is_logged_and_next_run_happens(
    library_session, fast_delays, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[int] = []

    async def flaky(session, client) -> int:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return 3

    monkeypatch.setattr(retry_job, "retry_pending", flaky)
    with caplog.at_level(logging.INFO, logger=retry_job.logger.name), TestClient(create_app()):
        assert _wait_for(lambda: len(calls) >= 2)
    failures = [r for r in caplog.records if r.getMessage() == "library retry failed"]
    assert failures and failures[0].exc_info is not None
    assert any("resolved 3" in r.getMessage() for r in caplog.records)


def test_nothing_runs_with_default_delay(library_session, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    async def fake(session, client) -> int:
        calls.append(1)
        return 0

    monkeypatch.setattr(retry_job, "retry_pending", fake)
    with TestClient(create_app()):
        time.sleep(0.1)
    assert calls == []
