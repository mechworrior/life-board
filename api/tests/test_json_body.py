import asyncio
import base64
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from lifeboard.core import json_body
from lifeboard.core.json_body import (
    ANON_MAX_BODY,
    INVALID_JSON,
    MAX_JSON_BODY_BYTES,
    MAX_JSON_DEPTH,
    InvalidJson,
    check_json,
    is_json_content_type,
)
from lifeboard.main import create_app
from tests.clients import anon_client, auth_client
from tests.fakes import raw_routes_plugin, serve_spa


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


def _chunks(body: bytes) -> Iterator[bytes]:
    """Streamed: no Content-Length to refuse it up front."""
    for i in range(0, len(body), 65536):
        yield body[i : i + 65536]


@pytest.fixture
def check_calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Sizes of the bodies check_json was called on."""
    calls: list[int] = []
    real = json_body.check_json

    def spy(body: bytes) -> None:
        calls.append(len(body))
        real(body)

    monkeypatch.setattr(json_body, "check_json", spy)
    return calls


JSON_TYPE = {"Content-Type": "application/json"}
HOSTILE_900K = (b"[" * 900 * 1024) + b"NaN"


@pytest.mark.parametrize("path", ["/", "/settings", "/docs"])
@pytest.mark.parametrize("signed_in", [False, True], ids=["anonymous", "signed-in"])
def test_non_api_bodies_are_never_parsed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    check_calls: list[int],
    path: str,
    signed_in: bool,
) -> None:
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<title>Life-Board</title>", encoding="utf-8")
    serve_spa(monkeypatch, static)
    app = create_app()
    client = auth_client(app) if signed_in else anon_client(app)
    headers = {"Content-Type": "application/json", "X-Lifeboard-CSRF": "1"}
    statuses = {
        client.post(path, content=body, headers=headers).status_code
        for body in (HOSTILE_900K, b'{"text": "ok"}', b"")
    }
    statuses.add(client.post(path, content=_chunks(HOSTILE_900K), headers=headers).status_code)
    assert check_calls == []
    # Routing's own answer, whatever the body; /docs is 401 before routing when anonymous.
    if path == "/docs" and not signed_in:
        assert statuses == {401}
    else:
        assert statuses == {404 if path == "/settings" else 405}


ANON_PATHS = ["/api/auth/login/begin", "/api/auth/register/begin", "/api/auth/login/finish"]


@pytest.mark.parametrize("path", ANON_PATHS)
@pytest.mark.parametrize("streamed", [False, True], ids=["content-length", "streamed"])
@pytest.mark.parametrize("content_type", ["application/json", "text/plain"])
def test_anonymous_body_over_the_cap_is_413(
    check_calls: list[int], path: str, streamed: bool, content_type: str
) -> None:
    client = anon_client(create_app())
    body = json.dumps({"setupToken": "a" * ANON_MAX_BODY}).encode()
    response = client.post(
        path,
        content=_chunks(body) if streamed else body,
        headers={"Content-Type": content_type, "X-Lifeboard-CSRF": "1"},
    )
    assert response.status_code == 413
    assert response.json() == {"detail": "Request body too large"}
    assert check_calls == []


def test_anonymous_body_at_the_cap_is_checked(check_calls: list[int]) -> None:
    client = anon_client(create_app())
    body = json.dumps({"setupToken": ""}).encode()
    body = json.dumps({"setupToken": "a" * (ANON_MAX_BODY - len(body))}).encode()
    assert len(body) == ANON_MAX_BODY
    response = client.post(
        "/api/auth/register/begin",
        content=body,
        headers={"Content-Type": "application/json", "X-Lifeboard-CSRF": "1"},
    )
    assert response.status_code != 413
    assert check_calls == [ANON_MAX_BODY]


def test_anonymous_cap_is_16_kib() -> None:
    # 16 anonymous senders of valid depth-63 64 KiB bodies pinned the server at 38 req/s.
    response = anon_client(create_app()).post(
        "/api/auth/register/finish",
        content=b" " * (16 * 1024 + 1),
        headers={"Content-Type": "application/json", "X-Lifeboard-CSRF": "1"},
    )
    assert response.status_code == 413


def _b64(size: int) -> str:
    return base64.urlsafe_b64encode(os.urandom(size)).rstrip(b"=").decode()


def test_largest_realistic_registration_fits_the_anonymous_cap(check_calls: list[int]) -> None:
    # Every field a browser may send, at its largest: a 1023-byte credential id, an RSA-4096
    # key, and "packed" attestation with a 512-byte signature and three 1.2 KB certificates.
    auth_data = 37 + 16 + 2 + 1023 + 541
    body = json.dumps(
        {
            "flowId": f"{_b64(150)}.{_b64(32)}",
            "setupToken": _b64(32),
            "credential": {
                "id": _b64(1023),
                "rawId": _b64(1023),
                "type": "public-key",
                "authenticatorAttachment": "cross-platform",
                "clientExtensionResults": {"credProps": {"rk": True}},
                "response": {
                    "clientDataJSON": _b64(260),
                    "attestationObject": _b64(auth_data + 512 + 3 * 1200 + 60),
                    "authenticatorData": _b64(auth_data),
                    "transports": ["usb", "nfc", "hybrid", "ble", "internal"],
                    "publicKeyAlgorithm": -257,
                    "publicKey": _b64(550),
                },
            },
        }
    ).encode()
    assert len(body) > 14_000
    response = anon_client(create_app()).post(
        "/api/auth/register/finish",
        content=body,
        headers={"Content-Type": "application/json", "X-Lifeboard-CSRF": "1"},
    )
    assert response.status_code != 413
    assert check_calls == [len(body)]


@pytest.mark.parametrize("streamed", [False, True], ids=["content-length", "streamed"])
def test_signed_in_body_past_the_anonymous_cap_is_accepted(
    client: TestClient, streamed: bool
) -> None:
    body = json.dumps({"text": "a" * 100 * 1024}).encode()
    response = client.post(
        "/api/raw/echo",
        content=_chunks(body) if streamed else body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 200
    assert response.json() == {"text": "a" * 100 * 1024}


@pytest.fixture
def offloaded(monkeypatch: pytest.MonkeyPatch) -> list[Callable[..., Any]]:
    """Functions JsonBodyMiddleware ran in the threadpool."""
    calls: list[Callable[..., Any]] = []
    real = json_body.run_in_threadpool

    async def spy(func: Callable[..., Any], *args: Any) -> Any:
        calls.append(func)
        return await real(func, *args)

    monkeypatch.setattr(json_body, "run_in_threadpool", spy)
    return calls


def test_big_bodies_are_checked_off_the_event_loop(
    client: TestClient, offloaded: list[Callable[..., Any]], check_calls: list[int]
) -> None:
    big = json.dumps({"text": "a" * ANON_MAX_BODY}).encode()
    assert client.post("/api/raw/echo", content=big, headers=JSON_TYPE).status_code == 200
    assert offloaded == [json_body.check_json] and check_calls == [len(big)]
    hostile = b"[" * (ANON_MAX_BODY + 1)
    response = client.post("/api/raw/echo", content=hostile, headers=JSON_TYPE)
    assert response.status_code == 422 and response.json() == INVALID_JSON
    assert len(offloaded) == 2


def test_small_bodies_are_checked_inline(
    client: TestClient, offloaded: list[Callable[..., Any]], check_calls: list[int]
) -> None:
    small = json.dumps({"text": "a" * (ANON_MAX_BODY - 20)}).encode()
    assert len(small) <= ANON_MAX_BODY
    assert client.post("/api/raw/echo", content=small, headers=JSON_TYPE).status_code == 200
    assert offloaded == [] and check_calls == [len(small)]


def test_exactly_the_anonymous_cap_is_checked_inline(
    client: TestClient, offloaded: list[Callable[..., Any]], check_calls: list[int]
) -> None:
    body = json.dumps({"text": ""}).encode()
    body = json.dumps({"text": "a" * (ANON_MAX_BODY - len(body))}).encode()
    assert len(body) == ANON_MAX_BODY
    assert client.post("/api/raw/echo", content=body, headers=JSON_TYPE).status_code == 200
    assert offloaded == [] and check_calls == [ANON_MAX_BODY]


def _run_middleware(headers: list[tuple[bytes, bytes]], messages: list[Message]):
    """JsonBodyMiddleware on a POST to /api/x: (receive calls, app calls, sent messages)."""
    received: list[Message] = []
    app_calls: list[Scope] = []
    sent: list[Message] = []

    async def receive() -> Message:
        message = messages.pop(0) if messages else {"type": "http.disconnect"}
        received.append(message)
        return message

    async def send(message: Message) -> None:
        sent.append(message)

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        app_calls.append(scope)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/x",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), *headers],
    }
    asyncio.run(json_body.JsonBodyMiddleware(app)(scope, receive, send))
    return received, app_calls, sent


def test_content_length_past_the_limit_is_refused_unread() -> None:
    length = str(MAX_JSON_BODY_BYTES + 1).encode()
    received, app_calls, sent = _run_middleware([(b"content-length", length)], [])
    assert received == [] and app_calls == []
    assert sent[0]["status"] == 413


def test_a_client_that_goes_away_mid_body_never_reaches_the_app() -> None:
    messages: list[Message] = [
        {"type": "http.request", "body": b'{"a": 1}', "more_body": True},
        {"type": "http.disconnect"},
    ]
    received, app_calls, sent = _run_middleware([], messages)
    assert len(received) == 2 and app_calls == [] and sent == []
