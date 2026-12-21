import threading
from datetime import UTC, datetime, timedelta

import pytest

from lifeboard.core import plugin_routes
from lifeboard.core.plugin import DateRange, Summary
from lifeboard.main import create_app
from lifeboard.plugins import dummy
from tests.clients import auth_client
from tests.fakes import FakePlugin


def test_list_plugins() -> None:
    response = auth_client(create_app()).get("/api/plugins")
    assert response.status_code == 200
    listed = response.json()
    assert {
        "id": "library",
        "name": "Ani Colle",
        "description": (
            "Books, figures and goods I own, lend, have on order and want, with NDL lookups "
            "for books and JAN barcodes for figures and goods."
        ),
    } in listed
    assert "dummy" not in {p["id"] for p in listed}  # the scaffold template is not registered


# The dummy plugin is the scaffold template, so the tests below serve it on its own app.


def test_dummy_hello() -> None:
    response = auth_client(create_app([dummy.plugin])).get("/api/dummy/hello")
    assert response.status_code == 200
    assert "message" in response.json()


def test_summaries_default_range() -> None:
    body = auth_client(create_app([dummy.plugin])).get("/api/summaries").json()
    result = body["results"]["dummy"]
    assert result["status"] == "ok"
    assert result["summary"]["metrics"] == {"pings": 3, "streak_days": 5}
    assert len(result["summary"]["attention"]) == 2


def test_summaries_echo_range() -> None:
    params = {"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"}
    body = auth_client(create_app()).get("/api/summaries", params=params).json()
    assert body["range"]["start"].startswith("2026-01-01T00:00:00")
    assert body["range"]["end"].startswith("2026-01-02T00:00:00")


def test_summaries_start_after_end_is_422() -> None:
    params = {"start": "2026-01-03T00:00:00Z", "end": "2026-01-02T00:00:00Z"}
    response = auth_client(create_app()).get("/api/summaries", params=params)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, list)
    assert detail[0]["loc"] == ["query", "start"]
    assert detail[0]["msg"] == "start must not be after end"
    assert detail[0]["type"] == "value_error"


def test_summary_error_isolated() -> None:
    app = create_app([FakePlugin("good"), FakePlugin("bad", fail=True)])
    response = auth_client(app).get("/api/summaries")
    assert response.status_code == 200
    results = response.json()["results"]
    assert results["good"]["status"] == "ok"
    assert results["bad"] == {"status": "error", "kind": "failed", "error": "Summary failed"}


def test_summary_error_does_not_leak_exception_text() -> None:
    async def handler(_: DateRange) -> Summary:
        raise RuntimeError("secret-token-123")

    app = create_app([FakePlugin("bad", handler=handler)])
    response = auth_client(app).get("/api/summaries")
    assert response.status_code == 200
    assert "secret-token-123" not in response.text


def test_summary_timeout_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()

    async def slow(_: DateRange) -> Summary:
        release.wait(30)
        return Summary(metrics={})

    real_acquire = plugin_routes._acquire

    def acquire(plugin, *args):
        # The short timeout is for `slow`; `good` gets a deadline no stall of a loaded
        # machine can reach, so the test asserts only that `slow` never takes `good` down.
        call, started, others = real_acquire(plugin, *args)
        if plugin.id == "good" and started:
            call.started += 100
        return call, started, others

    monkeypatch.setattr(plugin_routes, "_acquire", acquire)
    monkeypatch.setattr(plugin_routes, "SUMMARY_TIMEOUT_S", 0.2)
    app = create_app([FakePlugin("good"), FakePlugin("slow", handler=slow)])
    try:
        response = auth_client(app).get("/api/summaries")
    finally:
        release.set()
    assert response.status_code == 200
    results = response.json()["results"]
    assert results["good"]["status"] == "ok"
    assert results["slow"] == {
        "status": "error",
        "kind": "timeout",
        "error": "Summary timed out",
    }


def test_unserialisable_metrics_isolated() -> None:
    async def bad(_: DateRange) -> Summary:
        return Summary(metrics={"x": object()})

    app = create_app([FakePlugin("good"), FakePlugin("bad", handler=bad)])
    response = auth_client(app).get("/api/summaries")
    assert response.status_code == 200
    results = response.json()["results"]
    assert results["good"]["status"] == "ok"
    assert results["bad"] == {
        "status": "error",
        "kind": "invalid",
        "error": "Summary returned invalid data",
    }


def _ranges_for(params: dict[str, str]) -> DateRange:
    plugin = FakePlugin("good")
    response = auth_client(create_app([plugin])).get("/api/summaries", params=params)
    assert response.status_code == 200, response.text
    (window,) = plugin.ranges
    return window


def test_default_range_is_one_day() -> None:
    window = _ranges_for({})
    assert window.end - window.start == timedelta(days=1)


def test_naive_start_treated_as_utc() -> None:
    window = _ranges_for({"start": "2026-01-01T00:00:00", "end": "2026-01-02T00:00:00Z"})
    assert window.start == datetime(2026, 1, 1, tzinfo=UTC)
    assert window.start.utcoffset() == timedelta(0)


def test_naive_end_treated_as_utc() -> None:
    window = _ranges_for({"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00"})
    assert window.end == datetime(2026, 1, 2, tzinfo=UTC)
    assert window.end.utcoffset() == timedelta(0)


def test_offset_values_converted_to_utc() -> None:
    window = _ranges_for({"start": "2026-01-01T02:00:00+02:00", "end": "2026-01-02T00:00:00"})
    assert window.start == datetime(2026, 1, 1, tzinfo=UTC)
    assert window.start.utcoffset() == timedelta(0)
    assert window.end.utcoffset() == timedelta(0)
