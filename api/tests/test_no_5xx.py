"""No request body, however hostile, gets a 5xx from any route.

Walks every HTTP route of the app (core, auth, docs and plugin routers, raw Starlette routes and
mounts included), anonymous and signed in, and sends each one a fixed corpus of hostile bodies:
non-finite and overflowing numbers, deep nesting, lone surrogates, invalid UTF-8, empty and
non-JSON bodies, a huge string, wrong top-level types, and the bodies earlier review rounds found.

Those bodies are refused before most handlers run, so a second walk starts from a valid request
built from the OpenAPI schema and puts one hostile value at a time into every body field and query
parameter. New routes and fields are covered without adding anything here.

This is the stopping rule for the anonymous-500 class: when a new 5xx is found, add its body (or
its shape) to the corpus here, then fix it.
"""

import json
import re
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lifeboard.core import registry
from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE
from lifeboard.core.sync import sync_handlers
from lifeboard.main import create_app
from tests.clients import BASE_URL, anon_client, session_cookie
from tests.fakes import raw_routes_plugin
from tests.test_auth_routes import setup_token
from tests.test_auth_sessions import _all_routes

API_DIR = Path(__file__).resolve().parents[1]
DEEP = 1000
JSON = "application/json"


def _app() -> FastAPI:
    return create_app([*registry.PLUGINS, raw_routes_plugin()])


def _fill_path(path: str, value: str = "11111111-2222-4333-8444-555555555555") -> str:
    return re.sub(r"\{[^}]+\}", value, path)


def _requests(app: FastAPI) -> list[tuple[str, str]]:
    """(method, url) for every HTTP route, path parameters filled with a UUID."""
    out = set()
    for kind, path, methods in _all_routes(app):
        if kind != "http":
            continue
        url = _fill_path(path)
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


BOUNDARY = "lbphotos"


def _multipart(*parts: tuple[str, bytes], boundary: str = BOUNDARY) -> tuple[bytes, str]:
    """A multipart/form-data body of (header lines, content) parts, and its Content-Type."""
    body = b""
    for head, content in parts:
        body += f"--{boundary}\r\n{head}\r\n\r\n".encode() + content + b"\r\n"
    return body + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def _photo_corpus() -> list[tuple[str, bytes, str | None]]:
    """Bodies for the photo upload (a multipart route): images that are not, and envelopes that
    are broken. Other routes ignore them, which is part of the check."""
    file_head = (
        'Content-Disposition: form-data; name="file"; filename="p.jpg"\r\nContent-Type: image/jpeg'
    )
    id_head = 'Content-Disposition: form-data; name="id"'
    png_head = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + b"\xff" * 17
    cases: dict[str, tuple[bytes, str | None]] = {
        "empty_file": _multipart((file_head, b"")),
        "svg": _multipart((file_head, b'<svg xmlns="http://www.w3.org/2000/svg"/>')),
        "png_header_garbage": _multipart((file_head, png_head)),
        "png_huge_dims": _multipart((file_head, png_head[:16] + b"\x7f" * 8 + png_head[24:])),
        "jpeg_marker_only": _multipart((file_head, b"\xff\xd8\xff")),
        "jpeg_long_length": _multipart((file_head, b"\xff\xd8\xff\xe0\xff\xff" + b"\0" * 9)),
        "webp_cut": _multipart((file_head, b"RIFF\xff\xff\xff\xffWEBPVP8L")),
        "over_the_cap": _multipart((file_head, b"\xff\xd8\xff" + b"\0" * (8 * 1024 * 1024))),
        "no_filename": _multipart(('Content-Disposition: form-data; name="file"', b"text")),
        "nul_in_names": _multipart(
            ('Content-Disposition: form-data; name="fi\0le"; filename="a\0.jpg"', b"x")
        ),
        "id_not_a_uuid": _multipart((file_head, b"\xff\xd8\xff"), (id_head, b"nope")),
        "id_long": _multipart((file_head, b"\xff\xd8\xff"), (id_head, b"a" * 5000)),
        "id_nul_and_utf8": _multipart((file_head, b"\xff\xd8\xff"), (id_head, b"\0\xff\xfe")),
        "id_as_a_file": _multipart(
            (file_head, b"\xff\xd8\xff"),
            ('Content-Disposition: form-data; name="id"; filename="x"', b"y"),
        ),
        "id_twice": _multipart(
            (file_head, b"\xff\xd8\xff"),
            (id_head, b"6f1a3c9e-0000-4000-8000-000000000001"),
            (id_head, b"6f1a3c9e-0000-4000-8000-000000000002"),
        ),
        "many_files": _multipart(*[(file_head, b"\xff\xd8\xff")] * 50),
        "many_fields": _multipart(
            *[(f'Content-Disposition: form-data; name="f{n}"', b"1") for n in range(300)]
        ),
        "long_field": _multipart(('Content-Disposition: form-data; name="x"', b"a" * 100_000)),
        "no_boundary_end": (
            f"--{BOUNDARY}\r\n{file_head}\r\n\r\nabc".encode(),
            f"multipart/form-data; boundary={BOUNDARY}",
        ),
        "wrong_boundary": (
            b"--other\r\n\r\nabc\r\n--other--",
            f"multipart/form-data; boundary={BOUNDARY}",
        ),
        "no_boundary_param": (b"--x\r\n\r\n--x--", "multipart/form-data"),
        "utf8_boundary": _multipart((file_head, b"x"), boundary="a b;c"),
        "nested_multipart": _multipart(
            ("Content-Type: multipart/mixed; boundary=in", b"--in\r\n\r\nx\r\n--in--")
        ),
        "binary_headers": (
            b"--lbphotos\r\n\xff\xfe\r\n\r\nx\r\n--lbphotos--",
            f"multipart/form-data; boundary={BOUNDARY}",
        ),
    }
    return [(f"photo:{name}", body, ctype) for name, (body, ctype) in cases.items()]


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
    return corpus + _photo_corpus()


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


KHAROSHTHI_ONE = "\U00010a40"  # isdigit() but not int()
# Hostile values of the right JSON type (as raw text); VALUES are mostly the wrong type.
TYPED_VALUES = VALUES | {
    "null": "null",
    "empty": '""',
    "nul": '"\\u0000"',
    "nul_inside": '"ab\\u0000cd"',
    "quotes": json.dumps("\"'%_\\*()"),
    "long": json.dumps("あ" * 5_000),
    "year_1": '"0001-01-01T00:00:00+14:00"',
    "year_9999": '"9999-12-31T23:59:59-14:00"',
    "min_date": '"0001-01-01"',
    "non_ascii_isbn13": json.dumps(KHAROSHTHI_ONE * 13),
    "non_ascii_isbn10": json.dumps(KHAROSHTHI_ONE * 10),
    "arabic_isbn13": json.dumps("٩٧٨٤٠٦٥٤١١١٠٠"),
    "int64_max": str(2**63 - 1),
    "int64_over": str(2**63),
    "int64_under": str(-(2**63) - 1),
    "negative": "-1",
    "empty_array": "[]",
    "empty_object": "{}",
    "true": "true",
}
SAMPLES = {"date-time": "2026-01-01T12:00:00+09:00", "date": "2026-01-01"}


class _Raw(str):
    """JSON text to insert as is."""


def _to_json(value: Any) -> str:
    if isinstance(value, _Raw):
        return str(value)
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(k)}:{_to_json(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(_to_json, value)) + "]"
    return json.dumps(value)


class _Schema:
    """Valid values for an OpenAPI schema, and the same with one part replaced."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec

    def resolve(self, schema: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in schema:
            return self.spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
        if "anyOf" in schema:
            return self.resolve(schema["anyOf"][0])
        return schema

    def sample(self, schema: dict[str, Any]) -> Any:
        """A valid value with only the required properties."""
        schema = self.resolve(schema)
        if "enum" in schema:
            return schema["enum"][0]
        if schema.get("type") == "object":
            required = schema.get("required", [])
            return {k: self.sample(schema["properties"][k]) for k in required}
        if schema.get("type") == "array":
            return [self.sample(schema["items"])]
        if schema.get("type") in ("integer", "number"):
            return 1
        if schema.get("type") == "boolean":
            return True
        return SAMPLES.get(schema.get("format", ""), "x")

    def hostile(self, schema: dict[str, Any], path: str = "") -> Iterator[tuple[str, Any]]:
        """(name, value) with every hostile value at every place in the schema, one at a time."""
        for name, raw in TYPED_VALUES.items():
            yield f"{path}:{name}", _Raw(raw)
        schema = self.resolve(schema)
        if schema.get("type") == "array":
            for name, value in self.hostile(schema["items"], f"{path}[]"):
                yield name, [value]
        for key, prop in schema.get("properties", {}).items():
            for name, value in self.hostile(prop, f"{path}.{key}"):
                yield name, self.sample(schema) | {key: value}


def _field_requests(app: FastAPI) -> Iterator[tuple[str, str, str, str | None, dict[str, str]]]:
    """(name, method, url, body, query) for every documented route: the valid request, then one
    hostile value at a time. PUTs come first, so GETs also read back what was accepted."""
    spec = app.openapi()
    schemas = _Schema(spec)
    operations = [
        (method.upper(), path, op)
        for path, methods in spec["paths"].items()
        for method, op in methods.items()
    ]
    for method, path, op in sorted(operations, key=lambda o: o[0] == "GET"):
        params = [p for p in op.get("parameters", []) if p["in"] == "query"]
        query = {p["name"]: str(schemas.sample(p["schema"])) for p in params if p["required"]}
        body = op.get("requestBody", {}).get("content", {}).get(JSON, {}).get("schema")
        bodies = [("valid", schemas.sample(body)), *schemas.hostile(body)] if body else []
        for name, value in bodies or [("valid", None)]:
            # A new id each time: an upsert ignores a second write with the same updated_at.
            url = _fill_path(path, str(uuid.uuid4()))
            yield name, method, url, None if value is None else _to_json(value), query
        for param in params:
            for name, raw in TYPED_VALUES.items():
                try:
                    text = json.loads(raw) if raw.startswith('"') else raw
                    text.encode()
                except UnicodeEncodeError:
                    continue  # a lone surrogate has no URL form
                hostile = query | {param["name"]: text}
                yield f"?{param['name']}:{name}", method, _fill_path(path), None, hostile


def test_no_hostile_field_or_query_gets_a_5xx() -> None:
    # Migrated, not create_tables(): virtual tables (FTS5) exist only in the migrations.
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    app = create_app()
    cookie = session_cookie()
    failures: list[tuple[str, str, int]] = []
    accepted: set[tuple[str, str]] = set()
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as client:
        for name, method, url, body, query in _field_requests(app):
            client.cookies.clear()
            client.cookies.set(SESSION_COOKIE, cookie)
            headers = {CSRF_HEADER: "1", "Content-Type": JSON}
            response = client.request(method, url, content=body, params=query, headers=headers)
            route = re.sub(r"[0-9a-f-]{36}", "{id}", url)
            if response.status_code >= 500:
                failures.append((f"{method} {route}", name, response.status_code))
            elif response.status_code == 200:
                accepted.add((f"{method} {route}", name))
            if response.status_code == 401 or url == "/api/auth/logout":
                cookie = session_cookie()
    assert not failures, "\n".join(map(str, failures))
    # The walk is only worth something if the handlers run and write.
    for route in (
        "PUT /api/library/items/{id}",
        "PUT /api/library/collections/{id}",
        "PUT /api/food/meals/{id}",
        "PUT /api/food/favourites/{id}",
        "PUT /api/food/goals/{id}",
        "PUT /api/food/settings",
        "GET /api/food/log",
        "PUT /api/fitness/workouts/{id}",
        "PUT /api/fitness/goals/{id}",
        "PUT /api/fitness/settings",
        "GET /api/fitness/log",
    ):
        assert (route, "valid") in accepted
    assert ("PUT /api/library/items/{id}", ".creators[].name:nul_inside") in accepted
    assert ("PUT /api/fitness/workouts/{id}", ".note:nul_inside") in accepted


def test_no_hostile_field_fails_a_synced_write() -> None:
    """The same walk over each body POST /api/sync passes on: its "failed" is a hidden 500."""
    command.upgrade(Config(toml_file=str(API_DIR / "pyproject.toml")), "head")
    app = create_app()
    schemas = _Schema(app.openapi())
    outcomes: dict[str, set[str]] = {}
    with TestClient(app, base_url=BASE_URL) as client:
        client.cookies.set(SESSION_COOKIE, session_cookie())
        for plugin in registry.PLUGINS:
            for handler in sync_handlers(plugin):
                ref = {"$ref": f"#/components/schemas/{handler.input_model.__name__}"}
                for name, value in [("valid", schemas.sample(ref)), *schemas.hostile(ref)]:
                    operation = {"plugin": plugin.id, "kind": handler.kind, "id": str(uuid.uuid4())}
                    body = _to_json({"operations": [operation | {"body": value}]})
                    headers = {CSRF_HEADER: "1", "Content-Type": JSON}
                    response = client.post("/api/sync", content=body, headers=headers)
                    if response.status_code == 422:  # refused by JsonBodyMiddleware
                        continue
                    status = response.json()["results"][0]["status"]
                    outcomes.setdefault(status, set()).add(f"{plugin.id}/{handler.kind}:{name}")
    assert "failed" not in outcomes, outcomes["failed"]
    for kind in (
        "library/items",
        "library/collections",
        "food/meals",
        "food/favourites",
        "fitness/workouts",
    ):
        assert f"{kind}:valid" in outcomes["applied"]
