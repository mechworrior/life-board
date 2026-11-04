import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from lifeboard.main import create_app


def test_registered_routes_and_summary(library_session) -> None:
    client = TestClient(create_app())
    plugins = client.get("/api/plugins").json()
    assert {p["id"] for p in plugins} >= {"library"}

    now = datetime.now(UTC).isoformat()
    body = {"status": "lent", "title": "Mine", "created_at": now, "updated_at": now}
    response = client.put(f"/api/library/items/{uuid.uuid4()}", json=body)
    assert response.status_code == 200

    result = client.get("/api/summaries").json()["results"]["library"]
    assert result["status"] == "ok"
    assert result["summary"]["metrics"]["lent"] == 1
