import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlmodel import Session

from lifeboard.core.db import get_engine
from lifeboard.main import create_app
from tests.clients import auth_client

API_DIR = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)


def body(changed: int = 0, **fields: Any) -> dict[str, Any]:
    """A PUT body, last changed so many minutes after T0."""
    at = T0 + timedelta(minutes=changed)
    return {"created_at": T0.isoformat(), "updated_at": at.isoformat(), **fields}


def workout(changed: int = 0, **fields: Any) -> dict[str, Any]:
    return body(changed, **{"day": "2026-12-15"} | fields)


class Fitness:
    """The app's fitness routes, with the bodies a device sends. `changed`: minutes after T0."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def put(self, path: str, json: dict[str, Any], status: int = 200) -> dict[str, Any]:
        response = self.client.put(f"/api/fitness/{path}", json=json)
        assert response.status_code == status, response.text
        return response.json()

    def log_workout(self, id: str | None = None, changed: int = 0, **fields: Any):
        return self.put(f"workouts/{id or uuid.uuid4()}", workout(changed, **fields))

    def set_goal(self, from_day: str, per_week: int | None, changed: int = 0):
        goal = body(changed, from_day=from_day, per_week=per_week)
        return self.put(f"goals/{uuid.uuid4()}", goal)

    def settings(self, offset: int = 540, changed: int = 0) -> dict[str, Any]:
        at = (T0 + timedelta(minutes=changed)).isoformat()
        return self.put("settings", {"utc_offset_minutes": offset, "updated_at": at})

    def log(self, start: str = "2026-01-01", end: str = "2027-12-31") -> dict[str, Any]:
        response = self.client.get("/api/fitness/log", params={"start": start, "end": end})
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def fitness_session(data_dir: Path) -> Iterator[Session]:
    """A session on a fresh database migrated to head."""
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with Session(get_engine()) as session:
        yield session
    get_engine().dispose()


@pytest.fixture
def fitness(fitness_session: Session) -> Fitness:
    return Fitness(auth_client(create_app()))
