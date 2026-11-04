"""ASGI middleware that keeps /api requests away from the SPA fallback."""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_HTML_TYPES = {"text/html", "application/xhtml+xml"}


def _is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _strip_html(accept: str) -> str:
    kept = [
        part for part in accept.split(",") if part.split(";")[0].strip().lower() not in _HTML_TYPES
    ]
    return ",".join(kept)


class ApiHttpMiddleware:
    """On /api: drop HTML from Accept (no SPA fallback) and serve HEAD as GET."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _is_api(scope["path"]):
            await self.app(scope, receive, send)
            return
        scope = dict(scope)
        scope["headers"] = [
            (k, _strip_html(v.decode("latin-1")).encode("latin-1") if k == b"accept" else v)
            for k, v in scope["headers"]
        ]
        if scope["method"] != "HEAD":
            await self.app(scope, receive, send)
            return
        scope["method"] = "GET"

        async def send_no_body(message: Message) -> None:
            if message["type"] == "http.response.body":
                if message.get("more_body", False):
                    return  # end the response once, on the final chunk
                message = {"type": "http.response.body", "body": b"", "more_body": False}
            await send(message)

        await self.app(scope, receive, send_no_body)
