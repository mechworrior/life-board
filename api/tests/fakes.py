import base64
import json
from collections.abc import Awaitable, Callable

from fastapi import APIRouter
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocket

from lifeboard.core.auth import b64url
from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, Summary
from lifeboard.core.webauthn import (
    AuthenticationCredential,
    RegistrationCredential,
    VerifiedRegistration,
    WebAuthnError,
)


class FakePlugin:
    description = "Fake plugin."
    tables: list = []
    tools: list = []

    def __init__(
        self,
        id: str,
        tables: list | None = None,
        fail: bool = False,
        handler: Callable[[DateRange], Awaitable[Summary]] | None = None,
    ) -> None:
        self.id = id
        self.name = id.title()
        self.fail = fail
        self.handler = handler
        self.ranges: list[DateRange] = []
        if tables is not None:
            self.tables = tables
        self.router = APIRouter()

        @self.router.get("/ping")
        async def ping() -> dict[str, str]:
            return {"pong": id}

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        self.ranges.append(range)
        if self.handler:
            return await self.handler(range)
        if self.fail:
            raise RuntimeError("boom")
        return Summary(
            metrics={"n": 1},
            attention=[AttentionItem(id="a", title="A", action="open")],
        )


class Echo(BaseModel):
    text: str


async def _raw(_: Request) -> PlainTextResponse:
    return PlainTextResponse("raw")


async def _mounted(scope: Scope, receive: Receive, send: Send) -> None:
    await JSONResponse({"mounted": scope["path"]})(scope, receive, send)


async def _ws(websocket: WebSocket) -> None:
    await websocket.accept()
    await websocket.send_text("hi")
    await websocket.close()


def raw_routes_plugin(id: str = "raw") -> FakePlugin:
    """A plugin whose router also has a plain Starlette route, a Mount, a websocket and a body."""
    plugin = FakePlugin(id)
    plugin.router.add_route("/raw", _raw, methods=["GET", "POST"])
    plugin.router.mount("/mounted", _mounted)
    plugin.router.add_websocket_route("/ws", _ws)

    @plugin.router.post("/echo")
    async def echo(body: Echo) -> Echo:
        return body

    return plugin


TEST_MARKER = "lifeboard-test"


def b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class FakeWebAuthn:
    """Accepts credentials whose clientDataJSON carries the expected challenge and TEST_MARKER.

    authenticatorData is the base64url of the new sign count; the public key is derived from
    the credential id.
    """

    def _check(self, client_data_json: str, kind: str, challenge: bytes, origin: str) -> None:
        try:
            data = json.loads(b64url_decode(client_data_json))
        except ValueError as e:
            raise WebAuthnError("bad clientDataJSON") from e
        expected = {
            "type": kind,
            "challenge": b64url(challenge),
            "origin": origin,
            "marker": TEST_MARKER,
        }
        if data != expected:
            raise WebAuthnError("client data mismatch")

    def verify_registration(
        self,
        credential: RegistrationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
    ) -> VerifiedRegistration:
        self._check(
            credential.response.client_data_json,
            "webauthn.create",
            expected_challenge,
            expected_origin,
        )
        return VerifiedRegistration(
            credential_id=credential.id,
            public_key=f"key:{credential.id}".encode(),
            sign_count=0,
            transports=credential.response.transports or [],
        )

    def verify_authentication(
        self,
        credential: AuthenticationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
        public_key: bytes,
        current_sign_count: int,
    ) -> int:
        self._check(
            credential.response.client_data_json,
            "webauthn.get",
            expected_challenge,
            expected_origin,
        )
        if public_key != f"key:{credential.id}".encode():
            raise WebAuthnError("wrong key")
        return int(b64url_decode(credential.response.authenticator_data))
