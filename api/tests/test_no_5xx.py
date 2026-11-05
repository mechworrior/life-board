"""No request body, however hostile, gets a 5xx from any route.

Walks every HTTP route of the app (core, auth, docs and plugin routers, raw Starlette routes and
mounts included), anonymous and signed in, and sends each one a fixed corpus of hostile bodies:
non-finite and overflowing numbers, deep nesting, lone surrogates, invalid UTF-8, empty and
non-JSON bodies, a huge string, wrong top-level types, and the bodies earlier review rounds found.

This is the stopping rule for the anonymous-500 class: when a new 5xx is found, add its body (or
its shape) to the corpus here, then fix it.
"""

import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lifeboard.core import registry
from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE
from lifeboard.main import create_app
from tests.clients import BASE_URL, anon_client, session_cookie
from tests.fakes import raw_routes_plugin
from tests.test_auth_routes import setup_token
from tests.test_auth_sessions import _all_routes

DEEP = 1000
JSON = "application/json"


def _app() -> FastAPI:
    return create_app([*registry.PLUGINS, raw_routes_plugin()])


def _requests(app: FastAPI) -> list[tuple[str, str]]:
    """(method, url) for every HTTP route, path parameters filled with a dummy value."""
    out = set()
    for kind, path, methods in _all_routes(app):
        if kind != "http":
            continue
        url = re.sub(r"\{[^}]+\}", "x", path)
        out |= {(method, url) for method in methods}
    return sorted(out)


REQUESTS = _requests(_app())


def _deep(n: int, open_: str, close: str, leaf: str = "1") -> str:
    return open_ * n + leaf + close * n


# Hostile JSON values (as raw text), each placed in several shapes below.
VALUES = {
    "nan": "NaN",
    "inf": "Infinity",
    "-inf": "-Infinity",
    "1e400": "1e400",
    "-1e400": "-1e400",
    "huge_int": "1" * 5000,  # past Python's int-str conversion limit
    "big_int": "9" * 4300,  # parses, but no float holds it
    "surrogate": '"\\ud800"',
    "low_surrogate": '"\\udfff"',
    "deep_array": _deep(990, "[", "]"),
    "deep_object": _deep(990, '{"a":', "}"),
}


def _credential(response: str, extensions: str) -> str:
    return (
        '{"id":"AAAA","rawId":"AAAA","type":"public-key",'
        f'"response":{response},"clientExtensionResults":{extensions}}}'
    )


LOGIN_RESPONSE = '{"clientDataJSON":"e30","authenticatorData":"AA","signature":"AA"}'
REGISTER_RESPONSE = '{"clientDataJSON":"e30","attestationObject":"AA"}'


def _shapes(flows: dict[str, str]) -> dict[str, Callable[[str], str]]:
    login, register, token = flows["login"], flows["register"], flows["token"]
    return {
        "top": lambda v: v,
        "fields": lambda v: f'{{"setupToken":{v},"flowId":{v},"credential":{v},"text":{v}}}',
        "list": lambda v: f"[{v}]",
        "surrogate_key": lambda v: f'{{"\\ud800":{v}}}',
        "login_extensions": lambda v: (
            f'{{"flowId":"{login}","credential":{_credential(LOGIN_RESPONSE, f'{{"x":{v}}}')}}}'
        ),
        "login_extensions_surrogate_key": lambda v: (
            f'{{"flowId":"{login}",'
            f'"credential":{_credential(LOGIN_RESPONSE, f'{{"\\ud800":{v}}}')}}}'
        ),
        "register_extensions": lambda v: (
            f'{{"flowId":"{register}","setupToken":"{token}",'
            f'"credential":{_credential(REGISTER_RESPONSE, f'{{"x":{v}}}')}}}'
        ),
    }


def _corpus(client: TestClient) -> list[tuple[str, bytes, str | None]]:
    """(id, raw body, Content-Type) for every hostile body, with real flow ids where a route
    would otherwise refuse the body before reaching the field."""
    token = setup_token()
    csrf = {CSRF_HEADER: "1"}
    register = client.post("/api/auth/register/begin", json={"setupToken": token}, headers=csrf)
    login = client.post("/api/auth/login/begin", headers=csrf)
    assert register.status_code == 200 and login.status_code == 200
    flows = {
        "login": login.json()["flowId"],
        "register": register.json()["flowId"],
        "token": token,
    }
    corpus: list[tuple[str, bytes, str | None]] = []
    for shape, build in _shapes(flows).items():
        for name, value in VALUES.items():
            corpus.append((f"{shape}:{name}", build(value).encode(), JSON))
    big = "A" * (2 * 1024 * 1024)
    corpus += [
        # Round 15, verbatim.
        (
            "r15:deep_login_extensions",
            _shapes(flows)["login_extensions"](_deep(DEEP - 10, "[", "]")).encode(),
            JSON,
        ),
        ("r15:setup_token_nan", b'{"setupToken": NaN}', JSON),
        ("r15:setup_token_deep", f'{{"setupToken": {_deep(990, "[", "]")}}}'.encode(), JSON),
        ("r15:surrogate_key_nan", b'{"\\ud800": NaN}', JSON),
        # Nesting.
        ("deep_object_1000", _deep(DEEP, '{"a":', "}").encode(), JSON),
        ("deep_array_1000", _deep(DEEP, "[", "]").encode(), JSON),
        ("deep_unclosed", ("[" * 100_000).encode(), JSON),
        ("deep_inside_string", json.dumps({"text": "[" * 5000}).encode(), JSON),
        # Text encodings.
        ("invalid_utf8", b'{"setupToken":"\xff\xfe"}', JSON),
        ("invalid_utf8_bare", b"\xff\xfe\xfd", JSON),
        ("invalid_utf8_text_plain", b'{"setupToken":"\xff"}', "text/plain"),
        ("invalid_utf8_no_type", b'{"text":"\xc3\x28"}', None),
        ("encoded_surrogate", b'{"text":"\xed\xa0\x80"}', JSON),
        ("utf8_bom", b'\xef\xbb\xbf{"text":"a"}', JSON),
        ("utf16", '{"text":"a"}'.encode("utf-16"), JSON),
        ("surrogate_value", b'{"setupToken":"\\ud800","text":"\\ud800"}', JSON),
        ("surrogate_key", b'{"\\ud800":1}', JSON),
        ("surrogate_pair_ok", b'{"text":"\\ud83d\\ude00"}', JSON),
        # Empty and non-JSON.
        ("empty", b"", JSON),
        ("empty_no_type", b"", None),
        ("not_json", b"{not json", JSON),
        ("not_json_no_type", b"{not json", None),
        ("plain_text", b"hello", "text/plain"),
        ("form", b"text=a&setupToken=b", "application/x-www-form-urlencoded"),
        ("vendor_json_nan", b'{"text": NaN}', "application/vnd.x+json; charset=utf-8"),
        ("json_upper_nan", b'{"text": NaN}', "Application/JSON"),
        ("trailing_garbage", b'{"text":"a"} x', JSON),
        # Size.
        ("huge_string", json.dumps({"text": big, "setupToken": big}).encode(), JSON),
        ("huge_string_no_type", json.dumps({"text": big}).encode(), None),
        # Wrong top-level types.
        ("top_array", b"[]", JSON),
        ("top_string", b'"x"', JSON),
        ("top_number", b"1", JSON),
        ("top_null", b"null", JSON),
        ("top_true", b"true", JSON),
    ]
    return corpus


@pytest.mark.parametrize("signed_in", [False, True], ids=["anonymous", "signed-in"])
@pytest.mark.parametrize(("method", "url"), REQUESTS, ids=[f"{m} {u}" for m, u in REQUESTS])
def test_no_hostile_body_gets_a_5xx(method: str, url: str, signed_in: bool) -> None:
    app = _app()
    client = anon_client(app)
    corpus = _corpus(client)
    cookie = session_cookie() if signed_in else None
    failures: list[tuple[str, int, str]] = []
    # One portal (event loop thread) for the whole corpus, not one per request.
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as raw:
        for name, body, content_type in corpus:
            headers: dict[str, Any] = {CSRF_HEADER: "1"}
            if content_type is not None:
                headers["Content-Type"] = content_type
            raw.cookies.clear()
            if cookie is not None:
                if url == "/api/auth/logout":  # it ended the previous one
                    cookie = session_cookie()
                raw.cookies.set(SESSION_COOKIE, cookie)
            response = raw.request(method, url, content=body, headers=headers)
            if response.status_code >= 500:
                failures.append((name, response.status_code, response.text[:120]))
    assert not failures, failures


def test_corpus_reaches_every_public_post_route() -> None:
    urls = {url for method, url in REQUESTS if method == "POST"}
    assert {
        "/api/auth/register/begin",
        "/api/auth/register/finish",
        "/api/auth/login/begin",
        "/api/auth/login/finish",
        "/api/auth/logout",
        "/api/raw/echo",
    } <= urls
