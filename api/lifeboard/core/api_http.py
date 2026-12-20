"""ASGI middleware that keeps /api requests away from the SPA fallback."""

import asyncio

from starlette._utils import get_route_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_HTML_TYPES = {"text/html", "application/xhtml+xml"}
_DISCONNECT: Message = {"type": "http.disconnect"}


def _is_under(route_path: str, root: str) -> bool:
    path = "/" + route_path.lstrip("/").lower()
    return path == root or path.startswith(f"{root}/")


def is_api(route_path: str) -> bool:
    """Whether a routing path (root_path stripped, see get_route_path) is under /api.

    Lenient on purpose: /API/... and //api/... count too. AuthMiddleware uses this same check,
    so whatever is treated as API here is also behind the session check.
    """
    return _is_under(route_path, "/api")


def is_mcp(route_path: str) -> bool:
    """Whether a routing path is under /mcp, as leniently as is_api: whatever could be taken for
    the MCP endpoint is behind its token check (core/mcp_server.py)."""
    return _is_under(route_path, "/mcp")


def _strip_html(accept: str) -> str:
    kept = [
        part for part in accept.split(",") if part.split(";")[0].strip().lower() not in _HTML_TYPES
    ]
    return ",".join(kept)


def _allow_head(message: Message) -> Message:
    """On a 405 that allows GET, allow HEAD too (we serve HEAD as GET)."""
    if message["status"] != 405:
        return message
    headers = []
    for key, value in message.get("headers", []):
        if key.lower() == b"allow":
            methods = [m.strip() for m in value.decode("latin-1").split(",") if m.strip()]
            if "GET" in methods and "HEAD" not in methods:
                value = ", ".join([*methods, "HEAD"]).encode("latin-1")
        headers.append((key, value))
    return {**message, "headers": headers}


class ApiHttpMiddleware:
    """On /api: drop HTML from Accept (no SPA fallback) and serve HEAD as GET."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_api(get_route_path(scope)):
            await self.app(scope, receive, send)
            return
        scope = dict(scope)
        scope["headers"] = [
            (k, _strip_html(v.decode("latin-1")).encode("latin-1") if k == b"accept" else v)
            for k, v in scope["headers"]
        ]

        async def send_api(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = _allow_head(message)
            await send(message)

        if scope["method"] != "HEAD":
            await self.app(scope, receive, send_api)
            return
        scope["method"] = "GET"
        # Starlette stops a streaming body on disconnect only below ASGI spec 2.4.
        scope["asgi"] = {**scope.get("asgi", {}), "spec_version": "2.3"}
        ended = asyncio.Event()

        async def send_no_body(message: Message) -> None:
            if ended.is_set():
                return
            if message["type"] == "http.response.body":
                # End on the first chunk; the app then sees a disconnect and stops.
                message = {"type": "http.response.body", "body": b"", "more_body": False}
                ended.set()
            await send_api(message)

        async def receive_until_ended() -> Message:
            incoming = asyncio.ensure_future(receive())
            waiter = asyncio.ensure_future(ended.wait())
            done, _ = await asyncio.wait({incoming, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if incoming in done:
                waiter.cancel()
                return incoming.result()
            incoming.cancel()
            return _DISCONNECT

        await self.app(scope, receive_until_ended, send_no_body)
