"""The app-wide 422 handler never echoes the input and never fails."""

import asyncio
import json
from typing import Any

import pytest
from fastapi.exceptions import RequestValidationError
from starlette.requests import Request

from lifeboard.core.auth import CSRF_HEADER
from lifeboard.main import create_app, validation_error
from tests.clients import anon_client


def _handle(errors: list[dict[str, Any]]) -> tuple[int, Any]:
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": []})
    response = asyncio.run(validation_error(request, RequestValidationError(errors)))
    body = bytes(response.body)
    assert body.isascii()
    return response.status_code, json.loads(body)


class Unprintable:
    def __str__(self) -> str:
        raise RuntimeError("no")


DEEP: list = []
_cursor = DEEP
for _ in range(5000):
    _cursor.append([])
    _cursor = _cursor[0]


@pytest.mark.parametrize(
    "input_",
    [float("nan"), float("inf"), b"\xff\xfe", "\ud800", {"\ud800": 1}, DEEP, 10**5000],
    ids=["nan", "inf", "bytes", "surrogate", "surrogate_key", "deep", "huge_int"],
)
def test_input_is_never_echoed(input_: Any) -> None:
    error = {"type": "string_type", "loc": ("body", "x", 0), "msg": "bad", "input": input_}
    status, body = _handle([error])
    assert status == 422
    assert body == {"detail": [{"type": "string_type", "loc": ["body", "x", 0], "msg": "bad"}]}


def test_ctx_and_loc_are_strings() -> None:
    error = {
        "type": "value_error",
        "loc": ("body", "\ud800", 1, True),
        "msg": "bad \ud800",
        "input": None,
        "ctx": {"error": ValueError("no"), "limit": 3.5, "pattern": "^x$"},
    }
    status, body = _handle([error])
    assert status == 422
    assert body["detail"] == [
        {
            "type": "value_error",
            "loc": ["body", "\ud800", 1, "True"],
            "msg": "bad \ud800",
            "ctx": {"error": "no", "limit": "3.5", "pattern": "^x$"},
        }
    ]


@pytest.mark.parametrize("ctx", [{"error": Unprintable()}, {"limit": 10**5000}])
def test_an_unencodable_error_gets_a_fixed_422(ctx: dict[str, Any]) -> None:
    error = {"type": "value_error", "loc": ("body",), "msg": "bad", "ctx": ctx}
    assert _handle([error]) == (422, {"detail": "Invalid request"})


def test_a_malformed_error_gets_a_fixed_422() -> None:
    assert _handle([{"loc": ("body",)}]) == (422, {"detail": "Invalid request"})


def test_non_json_body_with_invalid_utf8_is_a_422() -> None:
    # Declared as text, so FastAPI hands the raw bytes to validation (they never reach JSON).
    client = anon_client(create_app())
    response = client.post(
        "/api/auth/register/begin",
        content=b'{"setupToken":"\xff"}',
        headers={"Content-Type": "text/plain", CSRF_HEADER: "1"},
    )
    assert response.status_code == 422
    assert all("input" not in e for e in response.json()["detail"])
