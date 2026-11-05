"""ASGI middleware that forbids framing every response (clickjacking)."""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Framing only: no other CSP directives.
FRAMING_HEADERS = [
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
]


class FramingMiddleware:
    """Adds FRAMING_HEADERS to every HTTP response: SPA, API and docs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_framed(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *FRAMING_HEADERS]}
            await send(message)

        await self.app(scope, receive, send_framed)
