import base64
import hashlib
import hmac
import json
import threading
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_args

import pytest
from fastapi import APIRouter
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocket

from lifeboard.core import settings as settings_module
from lifeboard.core.auth import b64url
from lifeboard.core.plugin import AttentionItem, Ctx, DateRange, Summary
from lifeboard.core.webauthn import (
    AuthenticationCredential,
    RegistrationCredential,
    Transport,
    VerifiedAuthentication,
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
        ctx_handler: Callable[[Ctx], Awaitable[Summary]] | None = None,
    ) -> None:
        self.id = id
        self.name = id.title()
        self.fail = fail
        self.handler = handler
        self.ctx_handler = ctx_handler
        self.ranges: list[DateRange] = []
        if tables is not None:
            self.tables = tables
        self.router = APIRouter()

        @self.router.get("/ping")
        async def ping() -> dict[str, str]:
            return {"pong": id}

    async def summary(self, ctx: Ctx, range: DateRange) -> Summary:
        self.ranges.append(range)
        if self.ctx_handler:
            return await self.ctx_handler(ctx)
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
FAKE_AAGUID = "00000000-0000-4000-8000-000000000001"


def b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64json(data: dict[str, Any]) -> str:
    return b64url(json.dumps(data).encode())


def _rp_id_hash(rp_id: str) -> str:
    return hashlib.sha256(rp_id.encode()).hexdigest()


def _signature(key: bytes, auth_data: str, client_data_json: str) -> bytes:
    """Stand-in for a signature over authData || sha256(clientDataJSON): an HMAC keyed by the
    credential's secret, which doubles as its public key."""
    message = b64url_decode(auth_data) + hashlib.sha256(b64url_decode(client_data_json)).digest()
    return hmac.new(key, message, hashlib.sha256).digest()


@dataclass
class FakeAuthenticator:
    """A fake passkey that emits W3C-shaped JSON for FakeWebAuthn.

    clientDataJSON is the real JSON shape plus TEST_MARKER. attestationObject and
    authenticatorData are base64url JSON stand-ins for the CBOR/binary structures, carrying the
    fields a real verifier checks: rpIdHash, flags (up/uv/be/bs), signCount, aaguid, alg and the
    public key. The keyword arguments of register/authenticate produce the invalid variants.
    """

    cred_id: str = "cred-1"
    alg: int = -7
    backed_up: bool = True
    key: bytes = field(default=b"")  # per-credential secret, derived from cred_id when empty

    def __post_init__(self) -> None:
        self.key = self.key or hashlib.sha256(f"fake-key:{self.cred_id}".encode()).digest()

    def _auth_data(
        self, rp_id: str, user_verified: bool, sign_count: int, user_present: bool
    ) -> dict[str, Any]:
        return {
            "rpIdHash": _rp_id_hash(rp_id),
            "flags": {
                "up": user_present,
                "uv": user_verified,
                "be": self.backed_up,
                "bs": self.backed_up,
            },
            "signCount": sign_count,
        }

    def register(
        self,
        *,
        challenge: str,
        origin: str,
        rp_id: str,
        user_verified: bool = True,
        transports: tuple[str, ...] = ("internal", "hybrid"),
        user_present: bool = True,
        client_data_type: str = "webauthn.create",
        alg: int | None = None,
        raw_id: str | None = None,
        cross_origin: bool = False,
        sign_count: int = 0,
    ) -> dict[str, Any]:
        client_data = {
            "type": client_data_type,
            "challenge": challenge,
            "origin": origin,
            "marker": TEST_MARKER,
        } | ({"crossOrigin": True} if cross_origin else {})
        auth_data = self._auth_data(rp_id, user_verified, sign_count, user_present) | {
            "aaguid": FAKE_AAGUID,
            "alg": self.alg if alg is None else alg,
            "publicKey": b64url(self.key),
        }
        return {
            "id": self.cred_id,
            "rawId": raw_id or self.cred_id,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64json(client_data),
                "attestationObject": _b64json({"fmt": "none", "authData": auth_data}),
                "transports": list(transports),
            },
            "clientExtensionResults": {},
        }

    def authenticate(
        self,
        *,
        challenge: str,
        origin: str,
        rp_id: str,
        user_handle: bytes | None,
        sign_count: int,
        user_verified: bool = True,
        user_present: bool = True,
        client_data_type: str = "webauthn.get",
        raw_id: str | None = None,
        bad_signature: bool = False,
        cross_origin: bool = False,
    ) -> dict[str, Any]:
        client_data = {
            "type": client_data_type,
            "challenge": challenge,
            "origin": origin,
            "marker": TEST_MARKER,
        } | ({"crossOrigin": True} if cross_origin else {})
        auth_data = _b64json(self._auth_data(rp_id, user_verified, sign_count, user_present))
        client_data_json = _b64json(client_data)
        signature = _signature(self.key, auth_data, client_data_json)
        if bad_signature:
            signature = bytes([signature[0] ^ 1]) + signature[1:]
        response: dict[str, Any] = {
            "clientDataJSON": client_data_json,
            "authenticatorData": auth_data,
            "signature": b64url(signature),
        }
        if user_handle is not None:
            response["userHandle"] = b64url(user_handle)
        return {
            "id": self.cred_id,
            "rawId": raw_id or self.cred_id,
            "type": "public-key",
            "response": response,
            "clientExtensionResults": {},
        }


def _decode(value: str) -> bytes:
    try:
        return b64url_decode(value)
    except ValueError as e:
        raise WebAuthnError("bad encoding") from e


def _decode_json(value: str | None) -> dict[str, Any]:
    try:
        data = json.loads(b64url_decode(value or ""))
    except ValueError as e:
        raise WebAuthnError("bad encoding") from e
    if not isinstance(data, dict):
        raise WebAuthnError("bad encoding")
    return data


class FakeWebAuthn:
    """Verifies FakeAuthenticator output the way a real verifier would: id == rawId, client data
    type, challenge and origin, rp_id hash, user presence and verification, the algorithm on
    registration, and on login the user handle, the signature under the stored public key and
    the sign count.
    """

    def _ids(self, credential: RegistrationCredential | AuthenticationCredential) -> None:
        if credential.id != credential.raw_id:
            raise WebAuthnError("id and rawId differ")

    def _client_data(self, encoded: str, kind: str, challenge: bytes, origin: str) -> None:
        expected = {
            "type": kind,
            "challenge": b64url(challenge),
            "origin": origin,
            "marker": TEST_MARKER,
        }
        if _decode_json(encoded) != expected:
            raise WebAuthnError("client data mismatch")

    def _flags(self, auth: dict[str, Any], rp_id: str, require_uv: bool) -> dict[str, bool]:
        if auth.get("rpIdHash") != _rp_id_hash(rp_id):
            raise WebAuthnError("rp_id mismatch")
        flags = auth.get("flags") or {}
        if not flags.get("up"):
            raise WebAuthnError("user not present")
        if require_uv and not flags.get("uv"):
            raise WebAuthnError("user not verified")
        return flags

    def verify_registration(
        self,
        credential: RegistrationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
        require_user_verification: bool,
        supported_pub_key_algs: Sequence[int],
    ) -> VerifiedRegistration:
        self._ids(credential)
        response = credential.response
        self._client_data(
            response.client_data_json, "webauthn.create", expected_challenge, expected_origin
        )
        auth = _decode_json(response.attestation_object).get("authData") or {}
        flags = self._flags(auth, expected_rp_id, require_user_verification)
        if auth.get("alg") not in supported_pub_key_algs:
            raise WebAuthnError("unsupported algorithm")
        known = get_args(Transport)
        return VerifiedRegistration(
            credential_id=credential.id,
            public_key=b64url_decode(auth["publicKey"]),
            sign_count=auth["signCount"],
            transports=[t for t in response.transports or [] if t in known],
            aaguid=auth["aaguid"],
            credential_device_type="multi_device" if flags.get("be") else "single_device",
            credential_backed_up=bool(flags.get("bs")),
            user_verified=bool(flags.get("uv")),
        )

    def verify_authentication(
        self,
        credential: AuthenticationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
        require_user_verification: bool,
        expected_user_handle: bytes | None,
        public_key: bytes,
        current_sign_count: int,
    ) -> VerifiedAuthentication:
        self._ids(credential)
        response = credential.response
        self._client_data(
            response.client_data_json, "webauthn.get", expected_challenge, expected_origin
        )
        auth = _decode_json(response.authenticator_data)
        flags = self._flags(auth, expected_rp_id, require_user_verification)
        if expected_user_handle is not None and (
            response.user_handle is None or _decode(response.user_handle) != expected_user_handle
        ):
            raise WebAuthnError("user handle mismatch")
        signed = _signature(public_key, response.authenticator_data, response.client_data_json)
        if not hmac.compare_digest(_decode(response.signature), signed):
            raise WebAuthnError("bad signature")
        new_count = auth["signCount"]
        if (new_count or current_sign_count) and new_count <= current_sign_count:
            raise WebAuthnError("sign count did not increase")
        return VerifiedAuthentication(
            new_sign_count=new_count,
            credential_backed_up=bool(flags.get("bs")),
            credential_device_type="multi_device" if flags.get("be") else "single_device",
            user_verified=bool(flags.get("uv")),
        )


def system_exit_app():
    """uvicorn --factory target: a plugin whose summary() raises SystemExit."""
    from lifeboard.main import create_app

    async def exit_(_: DateRange) -> Summary:
        raise SystemExit(0)

    return create_app([FakePlugin("good"), FakePlugin("bad", handler=exit_)])


def computed_interrupt_app():
    """uvicorn --factory target: a metrics value whose computed field raises KeyboardInterrupt."""
    from pydantic import BaseModel, computed_field

    from lifeboard.main import create_app

    class Bomb(BaseModel):
        @computed_field
        @property
        def boom(self) -> int:
            raise KeyboardInterrupt

    async def bomb(_: DateRange) -> Summary:
        return Summary(metrics={"x": Bomb()})

    return create_app([FakePlugin("good"), FakePlugin("bad", handler=bomb)])


# Never set in a uvicorn child (the test kills the process); in-process tests set it.
HANG = threading.Event()


class HangingStrError(Exception):
    def __str__(self) -> str:
        HANG.wait()
        return "hanging str"


class HangingRepr:
    def __repr__(self) -> str:
        HANG.wait()
        return "hanging repr"


async def raise_hanging_str(_: DateRange) -> Summary:
    raise HangingStrError


async def return_hanging_repr(_: DateRange) -> Summary:
    return HangingRepr()  # type: ignore[return-value]  # not a Summary: ValidationError


def _hanging_app(handler: Callable[[DateRange], Awaitable[Summary]]):
    from lifeboard.core import plugin_routes
    from lifeboard.main import create_app

    plugin_routes.SUMMARY_TIMEOUT_S = 1.0
    return create_app([FakePlugin("good"), FakePlugin("bad", handler=handler)])


def hanging_str_app():
    """uvicorn --factory target: summary() raises an exception whose str() never returns."""
    return _hanging_app(raise_hanging_str)


def hanging_repr_app():
    """uvicorn --factory target: summary() returns an object whose repr() never returns."""
    return _hanging_app(return_hanging_repr)


def serve_spa(monkeypatch: pytest.MonkeyPatch, directory: Path | None) -> None:
    """Have the next create_app() serve the SPA from `directory` (via STATIC_DIR), or serve no
    SPA at all when None (no STATIC_DIR, and no packaged lifeboard/static)."""
    if directory is None:
        monkeypatch.delenv("STATIC_DIR", raising=False)
        monkeypatch.setattr(settings_module, "PACKAGED_STATIC_DIR", Path("/nonexistent-static"))
    else:
        monkeypatch.setenv("STATIC_DIR", str(directory))
    settings_module.get_settings.cache_clear()
