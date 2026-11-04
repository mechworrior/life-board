import base64
import secrets
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from lifeboard.core import auth_routes
from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE, b64url, hash_token
from lifeboard.core.auth_models import (
    CoreAuthChallenge,
    CoreCredential,
    CoreOwner,
    CoreSetupToken,
    utcnow,
)
from lifeboard.core.auth_routes import owner_user_handle
from lifeboard.core.db import get_engine
from lifeboard.core.settings import get_settings
from lifeboard.core.webauthn import get_webauthn
from lifeboard.main import create_app
from tests.clients import anon_client
from tests.fakes import FAKE_AAGUID, FakeAuthenticator, FakeWebAuthn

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


def setup_token(expires_in: timedelta = timedelta(minutes=15)) -> str:
    raw = secrets.token_urlsafe(32)
    with Session(get_engine()) as db:
        db.add(CoreSetupToken(token_hash=hash_token(raw), expires_at=utcnow() + expires_in))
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
    assert begin["options"]["allowCredentials"] == [
        {"id": "cred-1", "type": "public-key", "transports": ["internal", "hybrid"]}
    ]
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


def test_challenge_expiry(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    flow = client.post("/api/auth/login/begin").json()
    with Session(get_engine()) as db:
        row = db.exec(
            select(CoreAuthChallenge).where(CoreAuthChallenge.flow_id == flow["flowId"])
        ).one()
        row.expires_at = utcnow() - timedelta(seconds=1)
        db.add(row)
        db.commit()
    body = {
        "flowId": flow["flowId"],
        "credential": auth_credential(flow["options"]["challenge"], 1),
    }
    assert client.post("/api/auth/login/finish", json=body).status_code == 401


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
    assert login(client, 0).status_code == 200
    assert login(client, 0).status_code == 200


def test_default_verifier_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_URL", ORIGIN)
    client = anon_client(create_app())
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
    assert response.status_code == 503
    assert response.json() == {"detail": "Passkeys are not available yet"}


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
        db.add(row)
        db.commit()
    assert login(client, 1).status_code == 200
    with Session(get_engine()) as db:
        assert db.exec(select(CoreCredential)).one().credential_backed_up is True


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


def _challenge_rows() -> int:
    with Session(get_engine()) as db:
        return len(db.exec(select(CoreAuthChallenge)).all())


def test_live_challenges_are_capped(client: TestClient) -> None:
    assert register(client, setup_token()).status_code == 200
    flows = [client.post("/api/auth/login/begin").json() for _ in range(300)]
    assert _challenge_rows() <= 20
    oldest, newest = flows[0], flows[-1]
    body = {
        "flowId": oldest["flowId"],
        "credential": auth_credential(oldest["options"]["challenge"], 1),
    }
    assert client.post("/api/auth/login/finish", json=body).status_code == 401
    body = {
        "flowId": newest["flowId"],
        "credential": auth_credential(newest["options"]["challenge"], 1),
    }
    assert client.post("/api/auth/login/finish", json=body).status_code == 200


def test_expired_challenges_swept_on_begin(client: TestClient) -> None:
    for _ in range(3):
        client.post("/api/auth/login/begin")
    with Session(get_engine()) as db:
        for row in db.exec(select(CoreAuthChallenge)):
            row.expires_at = utcnow() - timedelta(seconds=1)
            db.add(row)
        db.commit()
    client.post("/api/auth/login/begin")
    assert _challenge_rows() == 1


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


def test_challenge_ttl(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert timedelta(minutes=5) == auth_routes.CHALLENGE_TTL
    assert register(client, setup_token()).status_code == 200
    t0 = utcnow()
    monkeypatch.setattr(auth_routes, "utcnow", lambda: t0)
    flows = [client.post("/api/auth/login/begin").json() for _ in range(2)]
    assert flows[0]["options"]["timeout"] == 300_000
    with Session(get_engine()) as db:
        rows = db.exec(select(CoreAuthChallenge)).all()
    assert {r.expires_at for r in rows} == {t0 + timedelta(minutes=5)}
    for count, flow, offset, expected in (
        (1, flows[0], timedelta(minutes=5) - timedelta(microseconds=1), 200),
        (2, flows[1], timedelta(minutes=5), 401),
    ):
        monkeypatch.setattr(auth_routes, "utcnow", lambda o=offset: t0 + o)
        body = {
            "flowId": flow["flowId"],
            "credential": auth_credential(flow["options"]["challenge"], count),
        }
        assert client.post("/api/auth/login/finish", json=body).status_code == expected
