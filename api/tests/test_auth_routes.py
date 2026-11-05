import base64
import hashlib
import hmac
import json
import secrets
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from lifeboard.core import auth_routes
from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE, b64url, create_session, hash_token
from lifeboard.core.auth_models import (
    CoreCredential,
    CoreOwner,
    CoreSession,
    CoreSetupToken,
    CoreUsedFlow,
    utcnow,
)
from lifeboard.core.auth_routes import owner_user_handle
from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings
from lifeboard.core.webauthn import get_webauthn
from lifeboard.main import create_app
from tests.clients import anon_client
from tests.fakes import FAKE_AAGUID, FakeAuthenticator, FakeWebAuthn, b64url_decode

ORIGIN = "https://localhost"
FAILED = {"detail": "Authentication failed"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("PUBLIC_URL", ORIGIN)
    app = create_app()
    app.dependency_overrides[get_webauthn] = FakeWebAuthn
    client = anon_client(app)
    client.headers[CSRF_HEADER] = "1"
    return client


def setup_token(
    expires_in: timedelta = timedelta(minutes=15), *, reset_passkeys: bool = False
) -> str:
    raw = secrets.token_urlsafe(32)
    with Session(get_engine()) as db:
        db.add(
            CoreSetupToken(
                token_hash=hash_token(raw),
                expires_at=utcnow() + expires_in,
                reset_passkeys=reset_passkeys,
            )
        )
        db.commit()
    return raw


RP_ID = "localhost"


def owner_handle() -> bytes:
    with Session(get_engine()) as db:
        return owner_user_handle(db)


def reg_credential(challenge: str, cred_id: str = "cred-1") -> dict[str, Any]:
    return FakeAuthenticator(cred_id).register(challenge=challenge, origin=ORIGIN, rp_id=RP_ID)


def auth_credential(challenge: str, sign_count: int, cred_id: str = "cred-1") -> dict[str, Any]:
    return FakeAuthenticator(cred_id).authenticate(
        challenge=challenge,
        origin=ORIGIN,
        rp_id=RP_ID,
        user_handle=owner_handle(),
        sign_count=sign_count,
    )


def register(client: TestClient, token: str | None, cred_id: str = "cred-1") -> Any:
    begin = client.post("/api/auth/register/begin", json={"setupToken": token})
    assert begin.status_code == 200, begin.text
    body = begin.json()
    return client.post(
        "/api/auth/register/finish",
        json={
            "flowId": body["flowId"],
            "setupToken": token,
            "credential": reg_credential(body["options"]["challenge"], cred_id),
        },
    )


def login(client: TestClient, sign_count: int, cred_id: str = "cred-1") -> Any:
    begin = client.post("/api/auth/login/begin")
    assert begin.status_code == 200, begin.text
    body = begin.json()
    credential = auth_credential(body["options"]["challenge"], sign_count, cred_id)
    return client.post(
        "/api/auth/login/finish", json={"flowId": body["flowId"], "credential": credential}
    )


def test_full_flow(client: TestClient) -> None:
    token = setup_token()
    begin = client.post("/api/auth/register/begin", json={"setupToken": token})
    assert begin.status_code == 200
    body = begin.json()
    options = body["options"]
    assert options["rp"] == {"id": "localhost", "name": "Life-Board"}
    assert options["user"]["name"] == "owner"
    assert len(base64.urlsafe_b64decode(options["user"]["id"] + "==")) == 32
    assert [p["alg"] for p in options["pubKeyCredParams"]] == [-7, -257]
    assert options["authenticatorSelection"]["residentKey"] == "required"
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert options["excludeCredentials"] == []
    assert len(base64.urlsafe_b64decode(options["challenge"] + "==")) == 32

    finish = client.post(
        "/api/auth/register/finish",
        json={
            "flowId": body["flowId"],
            "setupToken": token,
            "credential": reg_credential(options["challenge"]),
        },
    )
    assert finish.status_code == 200, finish.text
    assert set(finish.json()) == {"expiresAt"}
    cookie = finish.headers["set-cookie"].lower()
    assert cookie.startswith(SESSION_COOKIE.lower() + "=")
    assert {"httponly", "secure", "samesite=lax", "path=/"} <= {
        p.strip() for p in cookie.split(";")
    }
    assert client.get("/api/auth/me").status_code == 200
    assert client.get("/api/plugins").status_code == 200

    old = client.cookies.get(SESSION_COOKIE)
    assert client.post("/api/auth/logout").status_code == 204
    assert client.cookies.get(SESSION_COOKIE) is None
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.set(SESSION_COOKIE, old)
    assert client.get("/api/auth/me").status_code == 401  # replayed cookie is dead
    client.cookies.clear()

    begin = client.post("/api/auth/login/begin").json()
    assert begin["options"]["allowCredentials"] == []  # discoverable: nothing leaks
    assert begin["options"]["rpId"] == "localhost"
    assert begin["options"]["userVerification"] == "required"
    assert login(client, 1).status_code == 200
    assert client.get("/api/auth/me").status_code == 200

    # Adding another passkey needs a fresh setup token even when signed in.
    begin = client.post("/api/auth/register/begin", json={"setupToken": setup_token()})
    assert begin.status_code == 200
    assert [c["id"] for c in begin.json()["options"]["excludeCredentials"]] == ["cred-1"]
    assert register(client, setup_token(), "cred-2").status_code == 200


def test_session_alone_cannot_register(client: TestClient) -> None:
    token = setup_token()
    assert register(client, token).status_code == 200  # signed in now
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/register/begin", json={}).status_code == 403
    # A flow begun with a token cannot be finished on the session alone.
    flow = client.post("/api/auth/register/begin", json={"setupToken": setup_token()}).json()
    response = client.post(
        "/api/auth/register/finish",
        json={
            "flowId": flow["flowId"],
            "credential": reg_credential(flow["options"]["challenge"], "cred-2"),
        },
    )
    assert response.status_code == 403


def test_me_requires_session(client: TestClient) -> None:
    assert client.get("/api/auth/me").status_code == 401


def test_logout_is_idempotent(client: TestClient) -> None:
    assert client.post("/api/auth/logout").status_code == 204


def test_public_auth_posts_need_csrf_header(client: TestClient) -> None:
    del client.headers[CSRF_HEADER]
    for path in ("register/begin", "register/finish", "login/begin", "login/finish", "logout"):
        assert client.post(f"/api/auth/{path}", json={}).status_code == 403, path


def test_register_without_token_or_session_forbidden(client: TestClient) -> None:
    assert client.post("/api/auth/register/begin", json={}).status_code == 403
    response = client.post("/api/auth/register/begin", json={"setupToken": "nope"})
    assert response.status_code == 403


def test_setup_token_single_use(client: TestClient) -> None:
    token = setup_token()
    assert register(client, token).status_code == 200
    client.cookies.clear()
    response = client.post("/api/auth/register/begin", json={"setupToken": token})
    assert response.status_code == 403


def test_setup_token_rechecked_at_finish(client: TestClient) -> None:
    token = setup_token()
    flows = [client.post("/api/auth/register/begin", json={"setupToken": token}).json()]
    flows.append(client.post("/api/auth/register/begin", json={"setupToken": token}).json())
    for i, (flow, expected) in enumerate(zip(flows, (200, 403), strict=True)):
        client.cookies.clear()
        response = client.post(
            "/api/auth/register/finish",
            json={
                "flowId": flow["flowId"],
                "setupToken": token,
                "credential": reg_credential(flow["options"]["challenge"], f"cred-{i}"),
            },
        )
        assert response.status_code == expected


def test_setup_token_expiry(client: TestClient) -> None:
    token = setup_token(expires_in=timedelta(seconds=-1))
    response = client.post("/api/auth/register/begin", json={"setupToken": token})
    assert response.status_code == 403


def test_wrong_challenge_rejected(client: TestClient) -> None:
    token = setup_token()
    flow = client.post("/api/auth/register/begin", json={"setupToken": token}).json()
    response = client.post(
        "/api/auth/register/finish",
        json={
            "flowId": flow["flowId"],
            "setupToken": token,
            "credential": reg_credential(b64url(b"x" * 32)),
        },
    )
    assert response.status_code == 401
    assert response.json() == FAILED

    assert register(client, token).status_code == 200
    flow = client.post("/api/auth/login/begin").json()
    credential = auth_credential(b64url(b"x" * 32), 1)
    response = client.post(
        "/api/auth/login/finish", json={"flowId": flow["flowId"], "credential": credential}
    )
    assert response.status_code == 401
    assert response.json() == FAILED


def test_challenge_single_use(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    flow = client.post("/api/auth/login/begin").json()
    body = {
        "flowId": flow["flowId"],
        "credential": auth_credential(flow["options"]["challenge"], 1),
    }
    assert client.post("/api/auth/login/finish", json=body).status_code == 200
    body["credential"] = auth_credential(flow["options"]["challenge"], 2)
    response = client.post("/api/auth/login/finish", json=body)
    assert response.status_code == 401
    assert response.json() == FAILED


def test_challenge_kind_must_match(client: TestClient) -> None:
    token = setup_token()
    flow = client.post("/api/auth/login/begin").json()
    response = client.post(
        "/api/auth/register/finish",
        json={
            "flowId": flow["flowId"],
            "setupToken": token,
            "credential": reg_credential(flow["options"]["challenge"]),
        },
    )
    assert response.status_code == 401
    assert register(client, token).status_code == 200
    flow = client.post("/api/auth/register/begin", json={"setupToken": setup_token()}).json()
    body = {
        "flowId": flow["flowId"],
        "credential": auth_credential(flow["options"]["challenge"], 1),
    }
    assert client.post("/api/auth/login/finish", json=body).status_code == 401
    assert login(client, 1).status_code == 200  # the same credential works with a login flow


def test_unknown_credential_rejected(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    response = login(client, 1, cred_id="other")
    assert response.status_code == 401
    assert response.json() == FAILED


def test_sign_count_regression_rejected(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    assert login(client, 5).status_code == 200
    assert login(client, 5).status_code == 401
    assert login(client, 3).status_code == 401
    assert login(client, 0).status_code == 401
    assert login(client, 6).status_code == 200
    with Session(get_engine()) as db:
        row = db.exec(select(CoreCredential)).one()
    assert row.sign_count == 6
    assert row.last_used_at is not None


def test_zero_sign_count_authenticators_allowed(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    for _ in range(3):
        assert login(client, 0).status_code == 200
    with Session(get_engine()) as db:
        assert db.exec(select(CoreCredential)).one().sign_count == 0


def test_default_verifier_rejects_a_fake_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_URL", ORIGIN)
    client = anon_client(create_app())  # the real verifier
    client.headers[CSRF_HEADER] = "1"
    token = setup_token()
    flow = client.post("/api/auth/register/begin", json={"setupToken": token}).json()
    response = client.post(
        "/api/auth/register/finish",
        json={
            "flowId": flow["flowId"],
            "setupToken": token,
            "credential": reg_credential(flow["options"]["challenge"]),
        },
    )
    assert response.status_code == 401
    assert response.json() == FAILED
    assert _credential_ids() == []


def test_openapi_uses_camel_case() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    assert "flowId" in schemas["RegisterBeginResponse"]["properties"]
    assert "clientDataJSON" in schemas["AuthenticatorAttestationResponseJSON"]["properties"]
    assert "expiresAt" in schemas["Me"]["properties"]


def test_finish_rotates_the_callers_session(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    first = client.cookies.get(SESSION_COOKIE)
    assert login(client, 1).status_code == 200
    second = client.cookies.get(SESSION_COOKIE)
    assert register(client, setup_token(), "cred-2").status_code == 200
    third = client.cookies.get(SESSION_COOKIE)
    assert len({first, second, third}) == 3
    for old in (first, second):
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, old)
        assert client.get("/api/auth/me").status_code == 401
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, third)
    assert client.get("/api/auth/me").status_code == 200


def test_login_rotates_the_callers_session(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    first = client.cookies.get(SESSION_COOKIE)
    assert login(client, 1).status_code == 200  # sent with the first cookie
    second = client.cookies.get(SESSION_COOKIE)
    assert first != second
    for value, expected in ((first, 401), (second, 200)):
        assert _cookie_client(client, value).get("/api/auth/me").status_code == expected


class SpyWebAuthn(FakeWebAuthn):
    calls: list[dict[str, Any]] = []

    def verify_registration(self, credential: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return super().verify_registration(credential, **kwargs)

    def verify_authentication(self, credential: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return super().verify_authentication(credential, **kwargs)


def test_routes_pass_expected_values_to_the_verifier(client: TestClient) -> None:
    SpyWebAuthn.calls = []
    client.app.dependency_overrides[get_webauthn] = SpyWebAuthn  # type: ignore[attr-defined]
    assert register(client, setup_token()).status_code == 200
    assert login(client, 1).status_code == 200
    reg, auth = SpyWebAuthn.calls
    common = {"expected_origin": ORIGIN, "expected_rp_id": RP_ID}
    assert reg | common == reg
    assert auth | common == auth
    assert reg["require_user_verification"] is True
    assert auth["require_user_verification"] is True
    assert list(reg["supported_pub_key_algs"]) == [-7, -257]
    assert auth["expected_user_handle"] == owner_handle()


def test_credential_metadata_stored_and_refreshed(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    with Session(get_engine()) as db:
        row = db.exec(select(CoreCredential)).one()
    assert row.aaguid == FAKE_AAGUID
    assert row.credential_device_type == "multi_device"
    assert row.credential_backed_up is True
    assert row.user_verified is True
    with Session(get_engine()) as db:
        row.credential_backed_up = False
        row.credential_device_type = "single_device"
        row.user_verified = False
        db.add(row)
        db.commit()
    assert login(client, 1).status_code == 200
    with Session(get_engine()) as db:
        row = db.exec(select(CoreCredential)).one()
    assert row.credential_backed_up is True
    assert row.credential_device_type == "multi_device"
    assert row.user_verified is True


def test_login_rejects_a_foreign_user_handle(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    flow = client.post("/api/auth/login/begin").json()
    credential = FakeAuthenticator().authenticate(
        challenge=flow["options"]["challenge"],
        origin=ORIGIN,
        rp_id=RP_ID,
        user_handle=b"o" * 32,
        sign_count=1,
    )
    response = client.post(
        "/api/auth/login/finish", json={"flowId": flow["flowId"], "credential": credential}
    )
    assert response.status_code == 401


def _user_id(client: TestClient) -> str:
    begin = client.post("/api/auth/register/begin", json={"setupToken": setup_token()})
    return begin.json()["options"]["user"]["id"]


def test_user_handle_survives_session_secret_rotation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _user_id(client)
    assert len(base64.urlsafe_b64decode(first + "==")) == 32
    monkeypatch.setenv("SESSION_SECRET", "r" * 22 + "otated-secret-0123456789")
    get_settings.cache_clear()
    assert _user_id(client) == first
    with Session(get_engine()) as db:
        assert b64url(db.exec(select(CoreOwner)).one().user_handle) == first


def test_begin_options_have_no_nulls(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    for path, body in (("register/begin", {"setupToken": setup_token()}), ("login/begin", None)):
        text = client.post(f"/api/auth/{path}", json=body).text
        assert "null" not in text, path


def test_descriptor_transports_schema_is_not_nullable() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    transports = schemas["PublicKeyCredentialDescriptorJSON"]["properties"]["transports"]
    assert transports["type"] == "array"
    assert set(transports["items"]["enum"]) == {
        "ble",
        "cable",
        "hybrid",
        "internal",
        "nfc",
        "smart-card",
        "usb",
    }


class RacingWebAuthn(FakeWebAuthn):
    """Another finish claims the setup token while this one is verifying."""

    def verify_registration(self, credential: Any, **kwargs: Any) -> Any:
        with Session(get_engine()) as db:
            for row in db.exec(select(CoreSetupToken)):
                row.used_at = utcnow()
                db.add(row)
            db.commit()
        return super().verify_registration(credential, **kwargs)


def test_setup_token_claimed_concurrently_is_rejected(client: TestClient) -> None:
    client.app.dependency_overrides[get_webauthn] = RacingWebAuthn  # type: ignore[attr-defined]
    response = register(client, setup_token())
    assert response.status_code == 403
    with Session(get_engine()) as db:
        assert db.exec(select(CoreCredential)).all() == []
    assert client.cookies.get(SESSION_COOKIE) is None


def test_duplicate_credential_is_409_and_keeps_the_token(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    token = setup_token()
    response = register(client, token, "cred-1")
    assert response.status_code == 409
    assert response.json() == {"detail": "Passkey already registered"}
    with Session(get_engine()) as db:
        row = db.exec(
            select(CoreSetupToken).where(CoreSetupToken.token_hash == hash_token(token))
        ).one()
    assert row.used_at is None


def _total_rows() -> int:
    with Session(get_engine()) as db:
        names = db.exec(text("select name from sqlite_master where type='table'")).all()
        return sum(db.exec(text(f'select count(*) from "{n}"')).one()[0] for (n,) in names)


def test_anonymous_begins_write_nothing_and_keep_a_login_flow(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    client.cookies.clear()
    mine = client.post("/api/auth/login/begin").json()
    before = _total_rows()
    for _ in range(300):
        assert client.post("/api/auth/login/begin").status_code == 200
    assert _total_rows() == before
    body = {
        "flowId": mine["flowId"],
        "credential": auth_credential(mine["options"]["challenge"], 1),
    }
    assert client.post("/api/auth/login/finish", json=body).status_code == 200


def test_anonymous_begins_keep_a_register_flow(client: TestClient) -> None:
    token = setup_token()
    mine = client.post("/api/auth/register/begin", json={"setupToken": token}).json()
    before = _total_rows()
    for _ in range(300):
        assert client.post("/api/auth/login/begin").status_code == 200
    assert _total_rows() == before
    body = {
        "flowId": mine["flowId"],
        "setupToken": token,
        "credential": reg_credential(mine["options"]["challenge"]),
    }
    assert client.post("/api/auth/register/finish", json=body).status_code == 200


def _finish_login(client: TestClient, flow: dict[str, Any], count: int) -> int:
    body = {
        "flowId": flow["flowId"],
        "credential": auth_credential(flow["options"]["challenge"], count),
    }
    return client.post("/api/auth/login/finish", json=body).status_code


def _reflow(flow_id: str, **changes: Any) -> str:
    """The same flow id with its payload changed and the original signature kept."""
    payload, _, mac = flow_id.rpartition(".")
    data = json.loads(b64url_decode(payload)) | changes
    return f"{b64url(json.dumps(data).encode())}.{mac}"


def test_tampered_flow_id_rejected(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    flow = client.post("/api/auth/login/begin").json()
    payload, _, mac = flow["flowId"].rpartition(".")
    flipped = ("A" if mac[0] != "A" else "B") + mac[1:]
    data = json.loads(b64url_decode(payload))
    for bad in (
        f"{payload}.{flipped}",
        payload,
        "",
        "x.y",
        _reflow(flow["flowId"], exp=data["exp"] + 10**9),
        _reflow(flow["flowId"], kind="register"),
    ):
        assert _finish_login(client, flow | {"flowId": bad}, 1) == 401, bad
    assert _finish_login(client, flow, 1) == 200


def test_flow_signed_with_an_old_secret_rejected(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert register(client, setup_token()).status_code == 200
    flow = client.post("/api/auth/login/begin").json()
    monkeypatch.setenv("SESSION_SECRET", "r" * 22 + "otated-secret-0123456789")
    get_settings.cache_clear()
    assert _finish_login(client, flow, 1) == 401
    assert login(client, 1).status_code == 200


def test_flow_key_is_not_the_session_key(client: TestClient) -> None:
    flow_id = client.post("/api/auth/login/begin").json()["flowId"]
    payload, _, mac = flow_id.rpartition(".")
    raw = hmac.new(get_settings().session_secret.encode(), payload.encode(), hashlib.sha256)
    assert mac != b64url(raw.digest())


def test_flow_ttl_boundary(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert timedelta(minutes=5) == auth_routes.CHALLENGE_TTL
    assert register(client, setup_token()).status_code == 200
    t0 = utcnow()
    monkeypatch.setattr(auth_routes, "utcnow", lambda: t0)
    flows = [client.post("/api/auth/login/begin").json() for _ in range(2)]
    assert flows[0]["options"]["timeout"] == 300_000
    for count, flow, offset, expected in (
        (1, flows[0], timedelta(minutes=5) - timedelta(microseconds=1), 200),
        (2, flows[1], timedelta(minutes=5), 401),
    ):
        monkeypatch.setattr(auth_routes, "utcnow", lambda o=offset: t0 + o)
        assert _finish_login(client, flow, count) == expected


def _used_flows() -> list[CoreUsedFlow]:
    with Session(get_engine()) as db:
        return list(db.exec(select(CoreUsedFlow)).all())


def test_only_successful_finishes_are_recorded(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    assert len(_used_flows()) == 1
    flow = client.post("/api/auth/login/begin").json()
    assert _finish_login(client, flow, 1) == 200
    used = _used_flows()
    assert [u.flow_hash for u in used][-1] == hashlib.sha256(flow["flowId"].encode()).hexdigest()
    before = _total_rows()
    flow = client.post("/api/auth/login/begin").json()
    bad = auth_credential(b64url(b"x" * 32), 2)
    response = client.post(
        "/api/auth/login/finish", json={"flowId": flow["flowId"], "credential": bad}
    )
    assert response.status_code == 401
    assert _total_rows() == before


def test_used_flows_swept_once_expired(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert register(client, setup_token()).status_code == 200
    t0 = utcnow()
    monkeypatch.setattr(auth_routes, "utcnow", lambda: t0 + timedelta(minutes=5))
    assert login(client, 1).status_code == 200
    assert len(_used_flows()) == 1


class RacingFlowWebAuthn(FakeWebAuthn):
    """A concurrent finish of the same flow records it while this one is verifying."""

    flow_id = ""

    def verify_authentication(self, credential: Any, **kwargs: Any) -> Any:
        with Session(get_engine()) as db:
            db.add(
                CoreUsedFlow(
                    flow_hash=hash_token(self.flow_id), expires_at=utcnow() + timedelta(minutes=5)
                )
            )
            db.commit()
        return super().verify_authentication(credential, **kwargs)


def test_concurrent_finish_of_one_flow_is_rejected(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    client.cookies.clear()
    flow = client.post("/api/auth/login/begin").json()
    RacingFlowWebAuthn.flow_id = flow["flowId"]
    client.app.dependency_overrides[get_webauthn] = RacingFlowWebAuthn  # type: ignore[attr-defined]
    assert _finish_login(client, flow, 1) == 401
    assert client.cookies.get(SESSION_COOKIE) is None
    with Session(get_engine()) as db:
        assert db.exec(select(CoreCredential)).one().sign_count == 0


@pytest.mark.parametrize("flow_id", ["\ud800.x", "x.\ud800", "é.é", "e30.x", "W10.x"])
def test_malformed_flow_id_rejected(client: TestClient, flow_id: str) -> None:
    body = {"flowId": flow_id, "credential": auth_credential(b64url(b"x" * 32), 1)}
    # json.dumps escapes lone surrogates, which the client's own encoder would refuse.
    response = client.post(
        "/api/auth/login/finish",
        content=json.dumps(body),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code in (401, 422)


BAD_FLOW_IDS = {
    "space_inside": lambda f: f[:5] + " " + f[5:],
    "leading_space": lambda f: " " + f,
    "trailing_space": lambda f: f + " ",
    "extra_dot": lambda f: f + ".AAAA",
    "double_dot": lambda f: f.replace(".", ".."),
    "plus": lambda f: f + "+",
    "slash": lambda f: "/" + f,
    "padding": lambda f: f + "=",
    "non_ascii": lambda f: f + "é",
}


def _finish_body(client: TestClient, route: str) -> dict[str, Any]:
    if route == "register":
        token = setup_token()
        begin = client.post("/api/auth/register/begin", json={"setupToken": token}).json()
        credential = reg_credential(begin["options"]["challenge"])
        return {"flowId": begin["flowId"], "setupToken": token, "credential": credential}
    assert register(client, setup_token()).status_code == 200
    client.cookies.clear()
    begin = client.post("/api/auth/login/begin").json()
    credential = auth_credential(begin["options"]["challenge"], 1)
    return {"flowId": begin["flowId"], "credential": credential}


@pytest.mark.parametrize("route", ["register", "login"])
@pytest.mark.parametrize("mutate", BAD_FLOW_IDS.values(), ids=BAD_FLOW_IDS)
def test_flow_id_outside_its_pattern_is_422(client: TestClient, route: str, mutate: Any) -> None:
    body = _finish_body(client, route)
    body["flowId"] = mutate(body["flowId"])
    response = client.post(f"/api/auth/{route}/finish", json=body)
    assert response.status_code == 422, response.text
    assert [e["loc"] for e in response.json()["detail"]] == [["body", "flowId"]]


@pytest.mark.parametrize("route", ["register", "login"])
def test_flow_id_pattern_control(client: TestClient, route: str) -> None:
    body = _finish_body(client, route)
    assert client.post(f"/api/auth/{route}/finish", json=body).status_code == 200


class CounterBlindWebAuthn(FakeWebAuthn):
    """Leaves the sign count to the route, so the route's own check is covered too."""

    def verify_authentication(self, credential: Any, **kwargs: Any) -> Any:
        return super().verify_authentication(credential, **kwargs | {"current_sign_count": 0})


def test_route_rejects_a_sign_count_regression_itself(client: TestClient) -> None:
    client.app.dependency_overrides[get_webauthn] = CounterBlindWebAuthn  # type: ignore[attr-defined]
    assert register(client, setup_token()).status_code == 200
    assert login(client, 5).status_code == 200
    used = len(_used_flows())
    assert login(client, 5).status_code == 401
    assert login(client, 3).status_code == 401
    assert login(client, 0).status_code == 401
    assert len(_used_flows()) == used  # refused before the flow is claimed
    assert login(client, 6).status_code == 200


def test_setup_token_expiry_boundary(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = utcnow()
    raw = secrets.token_urlsafe(32)
    with Session(get_engine()) as db:
        db.add(CoreSetupToken(token_hash=hash_token(raw), expires_at=t0))
        db.commit()
    for now, expected in ((t0 - timedelta(microseconds=1), 200), (t0, 403)):
        monkeypatch.setattr(auth_routes, "utcnow", lambda n=now: n)
        response = client.post("/api/auth/register/begin", json={"setupToken": raw})
        assert response.status_code == expected


def _cookie_client(client: TestClient, value: str) -> TestClient:
    other = TestClient(client.app, base_url=str(client.base_url))
    other.cookies.set(SESSION_COOKIE, value)
    return other


def test_registration_revokes_every_other_session(client: TestClient) -> None:
    with Session(get_engine()) as db:
        b, c = create_session(db), create_session(db)
    client.cookies.set(SESSION_COOKIE, b)
    response = register(client, setup_token())
    assert response.status_code == 200
    new = response.cookies[SESSION_COOKIE]
    assert new not in (b, c)
    for value, expected in ((b, 401), (c, 401), (new, 200)):
        assert _cookie_client(client, value).get("/api/auth/me").status_code == expected
    with Session(get_engine()) as db:
        assert len(db.exec(select(CoreSession)).all()) == 1
        assert len(db.exec(select(CoreCredential)).all()) == 1


class DuplicatingWebAuthn(FakeWebAuthn):
    """A concurrent finish stores the same credential while this one is verifying."""

    def verify_registration(self, credential: Any, **kwargs: Any) -> Any:
        verified = super().verify_registration(credential, **kwargs)
        with Session(get_engine()) as db:
            db.add(
                CoreCredential(
                    credential_id=verified.credential_id,
                    public_key=verified.public_key,
                    aaguid=verified.aaguid,
                    credential_device_type=verified.credential_device_type,
                    credential_backed_up=verified.credential_backed_up,
                    user_verified=verified.user_verified,
                )
            )
            db.commit()
        return verified


def test_duplicate_credential_race_is_409_and_keeps_the_token(client: TestClient) -> None:
    client.app.dependency_overrides[get_webauthn] = DuplicatingWebAuthn  # type: ignore[attr-defined]
    token = setup_token()
    response = register(client, token)
    assert response.status_code == 409
    assert response.json() == {"detail": "Passkey already registered"}
    assert client.cookies.get(SESSION_COOKIE) is None
    with Session(get_engine()) as db:
        assert len(db.exec(select(CoreCredential)).all()) == 1
        row = db.exec(
            select(CoreSetupToken).where(CoreSetupToken.token_hash == hash_token(token))
        ).one()
    assert row.used_at is None


def test_anonymous_login_begin_lists_no_credentials(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    client.cookies.clear()
    options = client.post("/api/auth/login/begin").json()["options"]
    assert options["allowCredentials"] == []
    assert "cred-1" not in json.dumps(options)


def test_core_owner_model_holds_one_row(tables: None) -> None:
    with Session(get_engine()) as db:
        db.add(CoreOwner(id=2, user_handle=b"x"))
        with pytest.raises(IntegrityError):
            db.commit()


def _credential_ids() -> list[str]:
    with Session(get_engine()) as db:
        return [c.credential_id for c in db.exec(select(CoreCredential)).all()]


def test_reset_token_revokes_every_other_passkey(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    assert register(client, setup_token(), "cred-2").status_code == 200
    client.cookies.clear()
    assert register(client, setup_token(reset_passkeys=True), "cred-3").status_code == 200
    assert _credential_ids() == ["cred-3"]
    client.cookies.clear()
    assert login(client, 1).status_code == 401
    assert login(client, 1, "cred-2").status_code == 401
    assert login(client, 1, "cred-3").status_code == 200


def test_plain_token_keeps_other_passkeys(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    client.cookies.clear()
    assert register(client, setup_token(), "cred-2").status_code == 200
    assert sorted(_credential_ids()) == ["cred-1", "cred-2"]
    client.cookies.clear()
    assert login(client, 1).status_code == 200


def test_failed_reset_registration_keeps_the_old_passkeys(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    # Re-registering the same credential is a 409, and must not delete anything.
    assert register(client, setup_token(reset_passkeys=True)).status_code == 409
    assert _credential_ids() == ["cred-1"]


def _login_racing_a_reset(client: TestClient, commits: int) -> tuple[Any, list[str]]:
    """Log in with cred-1 while a --reset-passkeys redeem for cred-3 lands after verification:
    straight away (commits=0) or once the login has committed `commits` times since."""
    reset_client = TestClient(client.app, base_url=str(client.base_url))
    reset_client.headers[CSRF_HEADER] = "1"
    token = setup_token(reset_passkeys=True)
    reset_cookies: list[str] = []
    state = {"armed": False, "left": commits}

    def reset() -> None:
        state["armed"] = False
        response = register(reset_client, token, "cred-3")
        assert response.status_code == 200, response.text
        reset_cookies.append(response.cookies[SESSION_COOKIE])

    def after_commit(_: Any) -> None:
        if state["armed"]:
            state["left"] -= 1
            if state["left"] == 0:
                reset()

    class PausingWebAuthn(FakeWebAuthn):
        def verify_authentication(self, credential: Any, **kwargs: Any) -> Any:
            verified = super().verify_authentication(credential, **kwargs)
            if commits == 0:
                reset()
            else:
                state["armed"] = True
            return verified

    client.app.dependency_overrides[get_webauthn] = PausingWebAuthn  # type: ignore[attr-defined]
    event.listen(Session, "after_commit", after_commit)
    try:
        response = login(client, 1)
    finally:
        event.remove(Session, "after_commit", after_commit)
    return response, reset_cookies


@pytest.mark.parametrize("commits", [0, 1, 2])
def test_login_racing_a_passkey_reset_keeps_no_session(client: TestClient, commits: int) -> None:
    assert register(client, setup_token()).status_code == 200
    client.cookies.clear()
    response, reset_cookies = _login_racing_a_reset(client, commits)
    assert len(reset_cookies) == 1, "the reset never ran"
    if commits < 2:  # the reset landed before the login's write: refused outright
        assert response.status_code == 401
    else:
        assert response.status_code == 200
        stolen = response.cookies[SESSION_COOKIE]
        assert _cookie_client(client, stolen).get("/api/auth/me").status_code == 401
    assert _cookie_client(client, reset_cookies[0]).get("/api/auth/me").status_code == 200
    assert _credential_ids() == ["cred-3"]


def test_sessions_are_tied_to_the_passkey_used(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    assert register(client, setup_token(), "cred-2").status_code == 200
    assert login(client, 1).status_code == 200
    with Session(get_engine()) as db:
        assert [r.credential_id for r in db.exec(select(CoreSession)).all()] == ["cred-1"]
    client.cookies.clear()
    assert register(client, setup_token(), "cred-3").status_code == 200
    with Session(get_engine()) as db:
        assert [r.credential_id for r in db.exec(select(CoreSession)).all()] == ["cred-3"]


def _race_logins(client: TestClient, stored: int, a: int, b: int) -> Any:
    """Login A (count a) pauses after reading the credential while login B (count b) completes."""
    assert register(client, setup_token()).status_code == 200
    if stored:
        assert login(client, stored).status_code == 200
    client.cookies.clear()
    other = TestClient(client.app, base_url=str(client.base_url))
    other.headers[CSRF_HEADER] = "1"
    paused: list[bool] = []
    finished: list[int] = []

    class PausingWebAuthn(FakeWebAuthn):
        def verify_authentication(self, credential: Any, **kwargs: Any) -> Any:
            if not paused:  # only A pauses; B runs through
                paused.append(True)
                finished.append(login(other, b).status_code)
            return super().verify_authentication(credential, **kwargs)

    client.app.dependency_overrides[get_webauthn] = PausingWebAuthn  # type: ignore[attr-defined]
    response = login(client, a)
    client.app.dependency_overrides[get_webauthn] = FakeWebAuthn  # type: ignore[attr-defined]
    assert finished == [200]
    return response


def _stored_sign_count() -> int:
    with Session(get_engine()) as db:
        return db.exec(select(CoreCredential)).one().sign_count


def test_a_stale_concurrent_login_cannot_lower_the_sign_count(client: TestClient) -> None:
    response = _race_logins(client, 5, 6, 7)
    assert response.status_code == 401
    assert client.cookies.get(SESSION_COOKIE) is None
    assert _stored_sign_count() == 7
    assert login(client, 7).status_code == 401
    assert login(client, 8).status_code == 200


@pytest.mark.parametrize("stored", [0, 5])
def test_concurrent_logins_with_the_same_count_admit_one(client: TestClient, stored: int) -> None:
    # A cloned authenticator: both copies send the same count, so only the first may sign in.
    response = _race_logins(client, stored, stored + 1, stored + 1)
    assert response.status_code == 401
    assert client.cookies.get(SESSION_COOKIE) is None
    assert _stored_sign_count() == stored + 1


@pytest.mark.parametrize(("stored", "b"), [(5, 6), (0, 5)])
def test_a_zero_count_login_racing_a_counting_one_is_refused(
    client: TestClient, stored: int, b: int
) -> None:
    # With stored 5 the verifier already refuses A; with stored 0 only the UPDATE guard can.
    response = _race_logins(client, stored, 0, b)
    assert response.status_code == 401
    assert client.cookies.get(SESSION_COOKIE) is None
    assert _stored_sign_count() == b
