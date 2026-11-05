import json

import pytest
from fastapi.testclient import TestClient

from lifeboard.core.json_body import (
    INVALID_JSON,
    MAX_JSON_BODY_BYTES,
    MAX_JSON_DEPTH,
    InvalidJson,
    check_json,
    is_json_content_type,
)
from lifeboard.main import create_app
from tests.clients import anon_client, auth_client
from tests.fakes import raw_routes_plugin


@pytest.mark.parametrize(
    "body",
    [
        b"NaN",
        b"[Infinity]",
        b'{"a": -Infinity}',
        b"1e400",
        b'{"a": [-1e400]}',
        b"1" * 5000,  # past the int-str conversion limit
        b'"\\ud800"',
        b'{"\\udfff": 1}',
        b'["ok", {"a": "x\\ud800y"}]',
        b'"\\ude00\\ud83d"',  # a pair in the wrong order is two lone surrogates
        b'"\xff"',
        b'"\xed\xa0\x80"',  # U+D800 encoded as UTF-8
        b"\xef\xbb\xbf{}",  # a BOM
        b"{not json",
        b"{} x",
        b"[" * (MAX_JSON_DEPTH + 1) + b"]" * (MAX_JSON_DEPTH + 1),
        b'{"a":' * (MAX_JSON_DEPTH + 1) + b"1" + b"}" * (MAX_JSON_DEPTH + 1),
        b"[" * 100_000,
    ],
)
def test_check_json_refuses(body: bytes) -> None:
    with pytest.raises(InvalidJson):
        check_json(body)


@pytest.mark.parametrize(
    "body",
    [
        b"{}",
        b"[]",
        b"1",
        b'"x"',
        b"null",
        b"1.5e300",
        b"9" * 4300,
        b'"\\ud83d\\ude00"',  # a valid pair
        "é\U0001f600".join(['"', '"']).encode(),
        b"[" * MAX_JSON_DEPTH + b"]" * MAX_JSON_DEPTH,
        json.dumps({"a": "[" * 1000 + "{" * 1000}).encode(),  # brackets inside strings
        json.dumps({"a": '\\"[[[' * 100}).encode(),  # escaped quotes inside strings
    ],
)
def test_check_json_accepts(body: bytes) -> None:
    check_json(body)


def test_depth_scan_is_linear_on_escaped_quotes() -> None:
    import time

    body = b'"' + b'\\"' * 400_000 + b"\\"  # unterminated, ends in a lone backslash
    start = time.perf_counter()
    with pytest.raises(InvalidJson):
        check_json(body)
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, True),
        ("", True),
        ("application/json", True),
        ("Application/JSON; charset=utf-8", True),
        ("application/vnd.api+json", True),
        ("text/plain", False),
        ("multipart/form-data; boundary=x", False),
        ("application/x-www-form-urlencoded", False),
        ("application/jsonp", False),
    ],
)
def test_json_content_types(value: str | None, expected: bool) -> None:
    assert is_json_content_type(value) is expected


@pytest.fixture
def client() -> TestClient:
    return auth_client(create_app([raw_routes_plugin()]))


def test_valid_body_reaches_the_route_unchanged(client: TestClient) -> None:
    body = '{"text": "caf\\u00e9 \\ud83d\\ude00"}'
    response = client.post(
        "/api/raw/echo", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 200
    assert response.json() == {"text": "café \U0001f600"}


@pytest.mark.parametrize("content_type", ["application/json", "application/x+json", None])
def test_hostile_body_is_a_fixed_422(client: TestClient, content_type: str | None) -> None:
    headers = {"Content-Type": content_type} if content_type else {}
    response = client.post("/api/raw/echo", content=b'{"text": NaN}', headers=headers)
    assert response.status_code == 422
    assert response.json() == INVALID_JSON


def test_other_content_types_pass_through(client: TestClient) -> None:
    # Not parsed as JSON by FastAPI, so the route's own validation answers.
    response = client.post(
        "/api/raw/echo", content=b'{"text": NaN}', headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 422
    assert response.json() != INVALID_JSON


def test_empty_body_reaches_fastapi(client: TestClient) -> None:
    response = client.post("/api/raw/echo", headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "missing"


def test_body_over_the_cap_is_413(client: TestClient) -> None:
    body = json.dumps({"text": "a" * MAX_JSON_BODY_BYTES}).encode()
    response = client.post(
        "/api/raw/echo", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413

    def chunks():  # streamed: no Content-Length to refuse it up front
        for i in range(0, len(body), 65536):
            yield body[i : i + 65536]

    response = client.post(
        "/api/raw/echo", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


def test_body_at_the_cap_is_accepted(client: TestClient) -> None:
    body = json.dumps({"text": ""}).encode()
    body = json.dumps({"text": "a" * (MAX_JSON_BODY_BYTES - len(body))}).encode()
    assert len(body) == MAX_JSON_BODY_BYTES
    response = client.post(
        "/api/raw/echo", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 200


def test_anonymous_protected_path_is_401_before_the_body_is_checked() -> None:
    client = anon_client(create_app([raw_routes_plugin()]))
    response = client.post(
        "/api/raw/echo",
        content=b"NaN",
        headers={"Content-Type": "application/json", "X-Lifeboard-CSRF": "1"},
    )
    assert response.status_code == 401


def test_public_route_gets_the_check() -> None:
    client = anon_client(create_app())
    response = client.post(
        "/api/auth/register/begin",
        content=b'{"setupToken": NaN}',
        headers={"Content-Type": "application/json", "X-Lifeboard-CSRF": "1"},
    )
    assert response.status_code == 422
    assert response.json() == INVALID_JSON
