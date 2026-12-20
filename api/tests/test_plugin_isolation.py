import asyncio
import threading
import time
from collections.abc import Awaitable
from contextvars import ContextVar
from typing import Any

import pytest
from sqlalchemy import Column, Integer, text
from sqlalchemy.orm import registry

from lifeboard.core import plugin_routes
from lifeboard.core.db import get_engine
from lifeboard.core.plugin import Ctx, DateRange, Summary
from lifeboard.main import create_app
from tests.clients import auth_client
from tests.fakes import FakePlugin


def test_plugins_get_separate_sessions() -> None:
    reg = registry()

    @reg.mapped
    class Row:
        __tablename__ = "t"
        id = Column(Integer, primary_key=True)

    reg.metadata.create_all(get_engine())
    seen: list[int] = []

    async def breaker(ctx: Ctx) -> Summary:
        seen.append(id(ctx.session))
        ctx.session.add(Row(id=1))
        ctx.session.add(Row(id=1))
        ctx.session.flush()  # IntegrityError leaves the session needing rollback
        return Summary(metrics={})

    async def healthy(ctx: Ctx) -> Summary:
        seen.append(id(ctx.session))
        ctx.session.execute(text("select 1"))
        return Summary(metrics={})

    app = create_app([FakePlugin("aa", ctx_handler=breaker), FakePlugin("bb", ctx_handler=healthy)])
    results = auth_client(app).get("/api/summaries").json()["results"]
    assert results["aa"]["kind"] == "failed"
    assert results["bb"]["status"] == "ok"
    assert len(set(seen)) == 2


def test_blocking_plugin_times_out_on_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Checks the wait each call is given, not how long this machine takes over it."""
    timeout_s = 30.0
    release = threading.Event()
    joining: ContextVar[str | None] = ContextVar("joining", default=None)
    waits: dict[str, float | None] = {}
    real_join, real_wait_for = plugin_routes._join, asyncio.wait_for

    async def blocker(_: DateRange) -> Summary:
        assert release.wait(60)
        return Summary(metrics={})

    async def join(plugin_id: str, *args: Any) -> dict[str, Any]:
        joining.set(plugin_id)
        return await real_join(plugin_id, *args)

    async def wait_for(future: Awaitable[Any], timeout: float | None) -> Any:
        if (plugin_id := joining.get()) is None:
            return await real_wait_for(future, timeout)
        waits[plugin_id] = timeout
        # The stuck call's time is up at once; the good one may take as long as it needs.
        return await real_wait_for(future, 0 if plugin_id == "slow" else None)

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", timeout_s)
    monkeypatch.setattr(plugin_routes, "_join", join)
    monkeypatch.setattr(asyncio, "wait_for", wait_for)
    app = create_app([FakePlugin("good"), FakePlugin("slow", handler=blocker)])
    try:
        results = auth_client(app).get("/api/summaries").json()["results"]
    finally:
        release.set()
    assert results["good"]["status"] == "ok"
    assert results["slow"]["kind"] == "timeout"
    assert waits["slow"] is not None
    assert waits["slow"] <= timeout_s


@pytest.mark.parametrize(
    ("params", "loc"),
    [
        ({"start": "0001-01-01T00:00:00+05:00"}, "start"),
        ({"start": "9999-12-31T23:59:59-05:00"}, "start"),
        ({"end": "0001-01-01T00:00:00"}, "end"),
        ({"end": "9999-12-31T23:59:59-05:00"}, "end"),
    ],
)
def test_range_edge_is_422(params: dict[str, str], loc: str) -> None:
    response = auth_client(create_app()).get("/api/summaries", params=params)
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["query", loc]


def test_plugin_cancelled_error_is_failed() -> None:
    async def cancelled(_: DateRange) -> Summary:
        raise asyncio.CancelledError

    app = create_app([FakePlugin("good"), FakePlugin("bad", handler=cancelled)])
    response = auth_client(app).get("/api/summaries")
    assert response.status_code == 200
    results = response.json()["results"]
    assert results["good"]["status"] == "ok"
    assert results["bad"]["kind"] == "failed"


def test_plugin_swallowing_cancellation_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    async def swallow(_: DateRange) -> Summary:
        try:
            await asyncio.sleep(2)
        except asyncio.CancelledError:
            return Summary(metrics={})
        return Summary(metrics={})

    async def swallow_blocking(_: DateRange) -> Summary:
        try:
            await asyncio.sleep(0)
            time.sleep(1)
        except asyncio.CancelledError:
            pass
        return Summary(metrics={})

    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.3)
    app = create_app(
        [FakePlugin("aa", handler=swallow), FakePlugin("bb", handler=swallow_blocking)]
    )
    results = auth_client(app).get("/api/summaries").json()["results"]
    assert results["aa"]["kind"] == "timeout"
    assert results["bb"]["kind"] == "timeout"


@pytest.mark.parametrize(
    "metrics",
    [
        {"x": float("nan")},
        {"x": float("inf")},
        {"x": float("-inf")},
        {"x": [1, {"y": float("nan")}]},
        {"x": {"y": [float("inf")]}},
    ],
)
def test_non_finite_metrics_are_invalid(metrics: dict) -> None:
    async def bad(_: DateRange) -> Summary:
        return Summary(metrics=metrics)

    app = create_app([FakePlugin("good"), FakePlugin("bad", handler=bad)])
    results = auth_client(app).get("/api/summaries").json()["results"]
    assert results["good"]["status"] == "ok"
    assert results["bad"]["kind"] == "invalid"


@pytest.mark.parametrize(
    "metrics",
    [{"x": 10**400}, {"x": [1, {"y": -(10**309)}]}, {"x": {"y": [2**1024]}}],
)
def test_metrics_overflowing_a_double_are_invalid(metrics: dict) -> None:
    async def bad(_: DateRange) -> Summary:
        return Summary(metrics=metrics)

    app = create_app([FakePlugin("good"), FakePlugin("bad", handler=bad)])
    results = auth_client(app).get("/api/summaries").json()["results"]
    assert results["good"]["status"] == "ok"
    assert results["bad"]["kind"] == "invalid"


def test_large_finite_int_metric_is_invalid() -> None:
    # A double holds it, but not exactly; see test_ints_beyond_js_safe_range_are_invalid.
    async def big(_: DateRange) -> Summary:
        return Summary(metrics={"x": 2**1023})

    app = create_app([FakePlugin("aa", handler=big)])
    assert auth_client(app).get("/api/summaries").json()["results"]["aa"]["kind"] == "invalid"


@pytest.mark.parametrize("value", ["253402300800", "0", "1.5", "-86400", "1e10"])
@pytest.mark.parametrize("loc", ["start", "end"])
def test_numeric_range_is_422(loc: str, value: str) -> None:
    response = auth_client(create_app()).get("/api/summaries", params={loc: value})
    assert response.status_code == 422, response.text
    detail = response.json()["detail"][0]
    assert detail["loc"] == ["query", loc]
    assert "input" not in detail  # never echoed, see main.validation_error
    assert "ISO-8601" in detail["msg"]
