"""ASGI middleware that refuses hostile JSON request bodies before any route parses them.

Every /api route (core, auth, plugin, raw Starlette) gets the same guarantee: a JSON body that
reaches it is valid UTF-8, valid JSON, at most MAX_JSON_DEPTH deep, holds only finite numbers,
and no string (key or value) holds a lone surrogate. So no later step can fail on it: not the
validation-error encoder, a recursive walk, a database bind, nor a hash.

Which bodies: every non-empty HTTP request body under /api (the routing path, by the same is_api
check AuthMiddleware uses) whose Content-Type is JSON by FastAPI's own rule (application/json or
application/*+json, case-insensitive, parameters ignored), or that has no Content-Type at all (a
route with strict_content_type=False, or a raw route calling request.json(), parses that as JSON
too). Bodies declared as another type (form, multipart, plain text) pass through untouched, so a
later upload route keeps working; FastAPI never parses those as JSON. Outside /api only the SPA
and docs are served, which take no body: those requests pass through unread, and routing
answers 404 or 405.

Runs inside AuthMiddleware (an anonymous caller still gets 401 on a protected path first, without
the body being read, and AuthMiddleware caps an anonymous body at ANON_MAX_BODY) and outside
routing, so no route can opt out.
"""

import email.message
import json
import math
import re
from typing import Any

from starlette._utils import get_route_path
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lifeboard.core.api_http import is_api

MAX_JSON_DEPTH = 64
MAX_JSON_BODY_BYTES = 1024 * 1024  # 1 MiB; nothing the app accepts comes close
ANON_MAX_BODY = 16 * 1024  # without a session; the largest real registration is about 14 KB

INVALID_JSON = {"detail": "Invalid JSON body"}
TOO_LARGE = {"detail": "Request body too large"}

# A whole string literal (to its closing quote, or to the end of an unterminated one), or one
# bracket. Possessive and unambiguous: every character is looked at once, so it is linear even on
# hostile input such as a long run of escaped quotes.
_TOKEN = re.compile(r'"(?:[^"\\]++|\\[\s\S]?)*+(?:"|\Z)|[][{}]')
_SURROGATE_ESCAPE = re.compile(r"\\u[dD][89a-fA-F]")
_SURROGATE = re.compile("[\ud800-\udfff]")


class InvalidJson(ValueError):
    """The body is not JSON this app accepts."""


def is_json_content_type(value: str | None) -> bool:
    """FastAPI's rule (fastapi/routing.py), plus a missing Content-Type."""
    if not value:
        return True
    message = email.message.Message()
    message["content-type"] = value
    subtype = message.get_content_subtype()
    return message.get_content_maintype() == "application" and (
        subtype == "json" or subtype.endswith("+json")
    )


def _too_deep(text: str, limit: int) -> bool:
    """Whether text nests arrays and objects deeper than limit, counted without recursion and
    before json.loads (whose C decoder can itself hit RecursionError). Brackets inside strings do
    not count."""
    depth = 0
    for token in _TOKEN.finditer(text):
        char = token.group()
        if char == "[" or char == "{":
            depth += 1
            if depth > limit:
                return True
        elif char == "]" or char == "}":
            depth -= 1
    return False


def _refuse_constant(name: str) -> Any:
    raise InvalidJson(f"{name} is not JSON")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise InvalidJson("number out of range")
    return value


def _has_lone_surrogate(value: Any) -> bool:
    """Any str key or value, however nested, holding a surrogate (a valid pair decodes to one
    code point, so only a lone one is left). Iterative."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if _SURROGATE.search(item):
                return True
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def check_json(body: bytes) -> None:
    """Raise InvalidJson unless body is JSON this app accepts (see the module docstring)."""
    try:
        text = body.decode("utf-8")  # strict: an encoded surrogate (ED A0 80) is refused too
    except UnicodeDecodeError:
        raise InvalidJson("not UTF-8") from None
    if _too_deep(text, MAX_JSON_DEPTH):
        raise InvalidJson("nested too deeply")
    try:
        value = json.loads(text, parse_constant=_refuse_constant, parse_float=_finite_float)
    except (ValueError, RecursionError) as e:  # JSONDecodeError, int digit limit, InvalidJson
        raise InvalidJson(str(e)) from None
    # Only a \uD800-\uDFFF escape can produce a surrogate: the UTF-8 decode above refuses them.
    if _SURROGATE_ESCAPE.search(text) and _has_lone_surrogate(value):
        raise InvalidJson("lone surrogate")


async def read_body(scope: Scope, receive: Receive, send: Send, limit: int) -> bytes | None:
    """The whole request body, or None once the request is over: a 413 was sent because the
    body is past limit (by Content-Length, or as it streams), or the client went away."""
    length = Headers(scope=scope).get("content-length", "")
    if length.isdigit() and int(length) > limit:
        await JSONResponse(TOO_LARGE, status_code=413)(scope, receive, send)
        return None
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":  # the client went away
            return None
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            await JSONResponse(TOO_LARGE, status_code=413)(scope, receive, send)
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def replay(body: bytes, receive: Receive) -> Receive:
    """A receive that hands the app the already-read body, then defers to the real one."""
    replayed = False

    async def receive_body() -> Message:
        nonlocal replayed
        if not replayed:
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return receive_body


class JsonBodyMiddleware:
    """Buffers a JSON request body under /api (see the module docstring), refuses it with a
    fixed 422 if check_json does or a 413 past MAX_JSON_BODY_BYTES, else replays it to the app
    unchanged. Bodies past ANON_MAX_BODY (only a signed-in caller can send one, see
    AuthMiddleware) are checked in the threadpool, so they cannot stall the event loop."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or not is_api(get_route_path(scope))
            or not is_json_content_type(Headers(scope=scope).get("content-type"))
        ):
            await self.app(scope, receive, send)
            return
        body = await read_body(scope, receive, send, MAX_JSON_BODY_BYTES)
        if body is None:
            return
        if body:
            try:
                if len(body) > ANON_MAX_BODY:
                    await run_in_threadpool(check_json, body)
                else:
                    check_json(body)
            except InvalidJson:
                await JSONResponse(INVALID_JSON, status_code=422)(scope, receive, send)
                return
        await self.app(scope, replay(body, receive), send)
