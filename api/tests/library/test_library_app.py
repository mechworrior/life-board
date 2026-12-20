import uuid
from datetime import UTC, datetime

from lifeboard.main import create_app
from tests.clients import anon_client, auth_client


def test_registered_routes_and_summary(library_session) -> None:
    client = auth_client(create_app())
    plugins = client.get("/api/plugins").json()
    assert {p["id"] for p in plugins} >= {"library"}

    now = datetime.now(UTC).isoformat()
    body = {"status": "lent", "title": "Mine", "created_at": now, "updated_at": now}
    response = client.put(f"/api/library/items/{uuid.uuid4()}", json=body)
    assert response.status_code == 200

    result = client.get("/api/summaries").json()["results"]["library"]
    assert result["status"] == "ok"
    assert result["summary"]["metrics"]["lent"] == 1


def test_library_routes_need_a_session(library_session) -> None:
    client = anon_client(create_app())
    assert client.get("/api/library/items").status_code == 401
    assert client.get("/api/library/lookup", params={"isbn": "9784065411100"}).status_code == 401
