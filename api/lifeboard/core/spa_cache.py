"""ASGI middleware that says how long browsers may keep the SPA's files."""

from starlette._utils import get_route_path
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from lifeboard.core.api_http import is_api

# Vite puts a hash of the content in these names, so a changed file is a new URL.
HASHED = "/assets/"


class SpaCacheMiddleware:
    """Hashed assets are kept for good. Everything else that is not /api, above all index.html
    and the service worker, is checked with the server each time, so an update is seen at once."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or is_api(path := get_route_path(scope)):
            await self.app(scope, receive, send)
            return

        async def send_cached(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                keep = path.startswith(HASHED) and message["status"] in (200, 206, 304)
                if headers.get("Content-Type", "").startswith("text/html"):
                    keep = False  # index.html, in place of an asset that is gone
                headers.setdefault(
                    "Cache-Control", "public, max-age=31536000, immutable" if keep else "no-cache"
                )
            await send(message)

        await self.app(scope, receive, send_cached)
