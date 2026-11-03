from fastapi.testclient import TestClient

from lifeboard.main import create_app
from tests.fakes import FakePlugin


def test_list_plugins() -> None:
    response = TestClient(create_app()).get("/api/plugins")
    assert response.status_code == 200
    assert response.json() == [
        {
            "id": "dummy",
            "name": "Dummy",
            "description": "Example plugin that proves the registry works.",
        }
    ]


def test_dummy_hello() -> None:
    response = TestClient(create_app()).get("/api/dummy/hello")
    assert response.status_code == 200
    assert "message" in response.json()


def test_summaries_default_range() -> None:
    body = TestClient(create_app()).get("/api/summaries").json()
    result = body["results"]["dummy"]
    assert result["status"] == "ok"
    assert result["summary"]["metrics"] == {"pings": 3, "streak_days": 5}
    assert len(result["summary"]["attention"]) == 2


def test_summaries_echo_range() -> None:
    params = {"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"}
    body = TestClient(create_app()).get("/api/summaries", params=params).json()
    assert body["range"]["start"].startswith("2026-01-01T00:00:00")
    assert body["range"]["end"].startswith("2026-01-02T00:00:00")


def test_summaries_start_after_end_is_422() -> None:
    params = {"start": "2026-01-03T00:00:00Z", "end": "2026-01-02T00:00:00Z"}
    assert TestClient(create_app()).get("/api/summaries", params=params).status_code == 422


def test_summary_error_isolated() -> None:
    app = create_app([FakePlugin("good"), FakePlugin("bad", fail=True)])
    response = TestClient(app).get("/api/summaries")
    assert response.status_code == 200
    results = response.json()["results"]
    assert results["good"]["status"] == "ok"
    assert results["bad"] == {"status": "error", "error": "RuntimeError: boom"}
