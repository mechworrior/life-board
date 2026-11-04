import base64
import json
import secrets
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from lifeboard.core.auth import CSRF_HEADER, SESSION_COOKIE, b64url, hash_token
from lifeboard.core.auth_models import CoreAuthChallenge, CoreCredential, CoreSetupToken, utcnow
from lifeboard.core.db import get_engine
from lifeboard.core.webauthn import get_webauthn
from lifeboard.main import create_app
from tests.clients import anon_client
from tests.fakes import TEST_MARKER, FakeWebAuthn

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


def _client_data(kind: str, challenge: str, origin: str = ORIGIN) -> str:
    data = {"type": kind, "challenge": challenge, "origin": origin, "marker": TEST_MARKER}
    return b64url(json.dumps(data).encode())


def reg_credential(challenge: str, cred_id: str = "cred-1") -> dict[str, Any]:
    return {
        "id": cred_id,
        "rawId": cred_id,
        "type": "public-key",
        "response": {
            "clientDataJSON": _client_data("webauthn.create", challenge),
            "attestationObject": b64url(b"none"),
            "transports": ["internal", "hybrid"],
        },
        "clientExtensionResults": {},
    }


def auth_credential(challenge: str, sign_count: int, cred_id: str = "cred-1") -> dict[str, Any]:
    return {
        "id": cred_id,
        "rawId": cred_id,
        "type": "public-key",
        "response": {
            "clientDataJSON": _client_data("webauthn.get", challenge),
            "authenticatorData": b64url(str(sign_count).encode()),
            "signature": b64url(b"sig"),
        },
        "clientExtensionResults": {},
    }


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
