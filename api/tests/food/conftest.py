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


def body(minutes: int = 0, **fields: Any) -> dict[str, Any]:
    """A PUT body, last changed so many minutes after T0."""
    at = T0 + timedelta(minutes=minutes)
    return {"created_at": T0.isoformat(), "updated_at": at.isoformat(), **fields}


def meal(minutes: int = 0, **fields: Any) -> dict[str, Any]:
    return body(minutes, **{"day": "2026-12-20", "slot": "lunch", "kcal": 500} | fields)


class Food:
    """The app's food routes, with the bodies a device sends."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def put(self, path: str, json: dict[str, Any], status: int = 200) -> dict[str, Any]:
        response = self.client.put(f"/api/food/{path}", json=json)
        assert response.status_code == status, response.text
        return response.json()

    def log_meal(self, id: str | None = None, minutes: int = 0, **fields: Any) -> dict[str, Any]:
        return self.put(f"meals/{id or uuid.uuid4()}", meal(minutes, **fields))

    def set_goal(self, from_day: str, kcal: int | None, minutes: int = 0) -> dict[str, Any]:
        return self.put(f"goals/{uuid.uuid4()}", body(minutes, from_day=from_day, kcal=kcal))

    def settings(self, dinner_from: str | None = "20:00", offset: int = 540, minutes: int = 0):
        at = (T0 + timedelta(minutes=minutes)).isoformat()
        return self.put(
            "settings",
            {"dinner_from": dinner_from, "utc_offset_minutes": offset, "updated_at": at},
        )

    def log(self, start: str = "2026-12-01", end: str = "2026-12-31") -> dict[str, Any]:
        response = self.client.get("/api/food/log", params={"start": start, "end": end})
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def food_session(data_dir: Path) -> Iterator[Session]:
    """A session on a fresh database migrated to head."""
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    with Session(get_engine()) as session:
        yield session
    get_engine().dispose()


@pytest.fixture
def food(food_session: Session) -> Food:
    return Food(auth_client(create_app()))
