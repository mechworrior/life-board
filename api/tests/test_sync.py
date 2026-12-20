"""POST /api/sync and the SyncHandler contract, with a fake plugin."""

import logging
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlmodel import Session

from lifeboard.core.json_body import MAX_JSON_BODY_BYTES
from lifeboard.core.plugin import SyncHandler, SyncRefused
from lifeboard.core.registry import PluginRegistryError, validate_plugins
from lifeboard.core.sync import MAX_OPERATIONS
from lifeboard.main import create_app
from tests.clients import anon_client, auth_client
from tests.fakes import FakePlugin

ID = "11111111-2222-4333-8444-555555555555"


class Note(BaseModel):
    text: str
    n: int = 0


class Store:
    """A last-write-wins store in memory: the highest n wins."""

    def __init__(self) -> None:
        self.rows: dict[str, Note] = {}
        self.calls: list[str] = []

    def apply(self, session: Session, id: UUID, body: Note) -> bool:
        assert session.connection().closed is False  # a working session
        self.calls.append(body.text)
        if body.text == "refuse":
            raise SyncRefused("not on a Sunday")
        if body.text == "http":
            raise HTTPException(422, "invalid ISBN")
        if body.text == "http-500":
            raise HTTPException(503, "busy")
        if body.text == "boom":
            raise RuntimeError("secret inside")
        row = self.rows.get(str(id))
        if row is None or body.n > row.n:
            self.rows[str(id)] = body
        return self.rows[str(id)].n == body.n


def _plugin(store: Store, **changes: Any) -> FakePlugin:
    plugin = FakePlugin("fake")
    plugin.sync = [replace(SyncHandler("notes", Note, store.apply), **changes)]  # type: ignore[attr-defined]
    return plugin


@pytest.fixture
def store() -> Store:
    return Store()


@pytest.fixture
def client(store: Store) -> TestClient:
    return auth_client(create_app([_plugin(store), FakePlugin("plain")]))


def _op(text: str = "hi", n: int = 1, id: str = ID, **kw: Any) -> dict[str, Any]:
    return {"plugin": "fake", "kind": "notes", "id": id, "body": {"text": text, "n": n}} | kw


def _send(client: TestClient, *operations: Any) -> httpx.Response:
    return client.post("/api/sync", json={"operations": list(operations)})


def _statuses(response: httpx.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [r["status"] for r in response.json()["results"]]


def test_applied_kept_and_a_repeat(client: TestClient, store: Store) -> None:
    assert _statuses(_send(client, _op("new", 2))) == ["applied"]
    assert _statuses(_send(client, _op("new", 2))) == ["applied"]
    assert _statuses(_send(client, _op("old", 1))) == ["kept"]
    assert store.rows == {ID: Note(text="new", n=2)}


def test_operations_run_in_order(client: TestClient, store: Store) -> None:
    texts = [f"t{i}" for i in range(20)]
    _statuses(_send(client, *[_op(t, i) for i, t in enumerate(texts)]))
    assert store.calls == texts


def test_one_bad_item_never_blocks_the_others(
    client: TestClient, store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    good = [str(uuid4()) for _ in range(2)]
    bad = [
        _op("refuse"),
        _op("http"),
        _op("boom"),
        _op("http-500"),
        _op(id="nope"),
        _op(body={"n": "x"}),
        _op(body=None),
        _op(body=[1]),
        _op(plugin="plain"),
        _op(plugin="missing"),
        _op(kind="other"),
    ]
    with caplog.at_level(logging.ERROR):
        response = _send(client, _op(id=good[0]), *bad, _op(id=good[1]))
    results = response.json()["results"]
    assert [r["status"] for r in results] == [
        "applied",
        "refused",
        "refused",
        "failed",
        "failed",
        *["refused"] * 7,
        "applied",
    ]
    assert sorted(store.rows) == sorted(good)
    details = [r["detail"] for r in results]
    assert details[1:3] == ["not on a Sunday", "invalid ISBN"]
    assert details[3:5] == [None, None]
    assert "secret inside" not in response.text
    assert "secret inside" in caplog.text
    assert details[6] == "text: Field required"
    assert all(d for r, d in zip(results, details, strict=True) if r["status"] == "refused")


def test_a_refusal_does_not_echo_the_input(client: TestClient) -> None:
    response = _send(client, _op(body={"text": "x", "n": "my diary"}))
    assert _statuses(response) == ["refused"]
    assert "my diary" not in response.text


def test_an_empty_batch(client: TestClient) -> None:
    assert _statuses(_send(client)) == []


def test_limits(client: TestClient, store: Store) -> None:
    many = [_op(id=str(uuid4())) for _ in range(MAX_OPERATIONS + 1)]
    assert _send(client, *many).status_code == 422
    assert _send(client, _op("x" * MAX_JSON_BODY_BYTES)).status_code == 413
    assert store.calls == []
    assert _statuses(_send(client, *many[:-1])) == ["applied"] * MAX_OPERATIONS


def test_needs_a_session_and_the_csrf_header(store: Store) -> None:
    app = create_app([_plugin(store)])
    body = {"operations": [_op()]}
    csrf = {"X-Lifeboard-CSRF": "1"}
    assert anon_client(app).post("/api/sync", json=body, headers=csrf).status_code == 401
    client = auth_client(app)
    del client.headers["X-Lifeboard-CSRF"]
    assert client.post("/api/sync", json=body).status_code == 403
    assert store.calls == []


async def _async_apply(session: Session, id: UUID, body: Note) -> bool:
    return True


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"kind": "Notes"}, "lowercase"),
        ({"kind": "a/b"}, "lowercase"),
        ({"kind": ""}, "lowercase"),
        ({"input_model": dict}, "pydantic model"),
        ({"apply": _async_apply}, "plain function"),
        ({"apply": None}, "plain function"),
    ],
)
def test_startup_refuses_a_bad_handler(store: Store, changes: dict, message: str) -> None:
    with pytest.raises(PluginRegistryError, match=message):
        validate_plugins([_plugin(store, **changes)])


def test_startup_refuses_a_duplicate_kind(store: Store) -> None:
    plugin = _plugin(store)
    plugin.sync *= 2  # type: ignore[attr-defined]
    with pytest.raises(PluginRegistryError, match="duplicate"):
        validate_plugins([plugin])


def test_two_plugins_may_use_the_same_kind(store: Store) -> None:
    other = Store()
    second = _plugin(other)
    second.id = "second"
    client = auth_client(create_app([_plugin(store), second]))
    assert _statuses(_send(client, _op("a"), _op("b", plugin="second"))) == ["applied"] * 2
    assert (store.calls, other.calls) == (["a"], ["b"])
