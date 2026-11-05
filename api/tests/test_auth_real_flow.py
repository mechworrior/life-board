"""The auth routes end to end with the real verifier (no get_webauthn override) and a software
passkey producing real attestations and signatures."""

import json
from typing import Any

import cbor2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session, select

from lifeboard.core.auth import CSRF_HEADER, b64url
from lifeboard.core.auth_models import CoreCredential
from lifeboard.core.db import get_engine
from lifeboard.core.webauthn import get_webauthn
from lifeboard.main import create_app
from tests.clients import anon_client
from tests.fakes import b64url_decode
from tests.soft_authenticator import EDDSA, SoftAuthenticator
from tests.test_auth_routes import FAILED, ORIGIN, RP_ID, _credential_ids, setup_token


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("PUBLIC_URL", ORIGIN)
    app = create_app()
    assert get_webauthn not in app.dependency_overrides
    client = anon_client(app)
    client.headers[CSRF_HEADER] = "1"
    return client


def register(
    client: TestClient, passkey: SoftAuthenticator, token: str, **overrides: Any
) -> tuple[Any, bytes]:
    """Finish a registration; returns the response and the user handle the passkey stores."""
    begin = client.post("/api/auth/register/begin", json={"setupToken": token})
    assert begin.status_code == 200, begin.text
    body = begin.json()
    options = body["options"]
    credential = passkey.register(
        challenge=options["challenge"], origin=ORIGIN, rp_id=options["rp"]["id"], **overrides
    )
    finish = client.post(
        "/api/auth/register/finish",
        json={"flowId": body["flowId"], "setupToken": token, "credential": credential},
    )
    return finish, b64url_decode(options["user"]["id"])


def login(client: TestClient, passkey: SoftAuthenticator, handle: bytes, sign_count: int) -> Any:
    begin = client.post("/api/auth/login/begin")
    assert begin.status_code == 200, begin.text
    body = begin.json()
    credential = passkey.authenticate(
        challenge=body["options"]["challenge"],
        origin=ORIGIN,
        rp_id=body["options"]["rpId"],
        user_handle=handle,
        sign_count=sign_count,
    )
    return client.post(
        "/api/auth/login/finish", json={"flowId": body["flowId"], "credential": credential}
    )


def test_register_logout_login(client: TestClient) -> None:
    passkey = SoftAuthenticator()
    finish, handle = register(client, passkey, setup_token())
    assert finish.status_code == 200, finish.text
    assert set(finish.json()) == {"expiresAt"}
    assert _credential_ids() == [passkey.id]
    assert client.get("/api/auth/me").status_code == 200

    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401

    response = login(client, passkey, handle, 1)
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"expiresAt"}
    assert client.get("/api/auth/me").status_code == 200


def test_packed_self_attestation_registers_and_logs_in(client: TestClient) -> None:
    passkey = SoftAuthenticator()
    finish, handle = register(client, passkey, setup_token(), self_attest=True)
    assert finish.status_code == 200, finish.text
    assert _credential_ids() == [passkey.id]
    assert client.get("/api/auth/me").status_code == 200
    client.post("/api/auth/logout")
    assert login(client, passkey, handle, 1).status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_login_failures_are_401(client: TestClient) -> None:
    passkey = SoftAuthenticator()
    _, handle = register(client, passkey, setup_token())
    assert login(client, passkey, handle, 3).status_code == 200
    client.post("/api/auth/logout")
    for response in (
        login(client, passkey, handle, 3),  # counter did not increase
        login(client, passkey, b"o" * 32, 4),  # another user's handle
        login(client, SoftAuthenticator(alg=EDDSA), handle, 4),  # same id, another key
    ):
        assert response.status_code == 401
        assert response.json() == FAILED
    assert client.get("/api/auth/me").status_code == 401


def _b64_json(data: dict[str, Any]) -> str:
    return b64url(json.dumps(data).encode())


HOSTILE_LOGIN = {
    "user_handle_not_base64url": lambda r: r.update(userHandle="A"),
    "client_data_fields_not_strings": lambda r: r.update(
        clientDataJSON=_b64_json({"type": 1, "challenge": 1, "origin": 1})
    ),
    "client_data_challenge_not_ascii": lambda r: r.update(
        clientDataJSON=_b64_json({"type": "webauthn.get", "challenge": "é", "origin": ORIGIN})
    ),
}


@pytest.mark.parametrize("mutate", HOSTILE_LOGIN.values(), ids=HOSTILE_LOGIN)
def test_anonymous_login_with_hostile_fields_is_401_not_500(
    client: TestClient, mutate: Any
) -> None:
    passkey = SoftAuthenticator()
    _, handle = register(client, passkey, setup_token())
    client.post("/api/auth/logout")
    begin = client.post("/api/auth/login/begin").json()
    credential = passkey.authenticate(
        challenge=begin["options"]["challenge"],
        origin=ORIGIN,
        rp_id=RP_ID,
        user_handle=handle,
        sign_count=1,
    )
    mutate(credential["response"])
    response = client.post(
        "/api/auth/login/finish", json={"flowId": begin["flowId"], "credential": credential}
    )
    assert response.status_code == 401
    assert response.json() == FAILED
    assert client.get("/api/auth/me").status_code == 401


def test_register_refuses_an_algorithm_not_offered(client: TestClient) -> None:
    finish, _ = register(client, SoftAuthenticator(alg=EDDSA), setup_token())
    assert finish.status_code == 401
    assert finish.json() == FAILED
    assert _credential_ids() == []


def test_garbage_credential_is_401_not_500(client: TestClient) -> None:
    token = setup_token()
    body = client.post("/api/auth/register/begin", json={"setupToken": token}).json()
    credential = SoftAuthenticator().register(
        challenge=body["options"]["challenge"], origin=ORIGIN, rp_id=RP_ID
    )
    credential["response"]["attestationObject"] = b64url(b"\xff\xff\xff")
    finish = client.post(
        "/api/auth/register/finish",
        json={"flowId": body["flowId"], "setupToken": token, "credential": credential},
    )
    assert finish.status_code == 401
    assert finish.json() == FAILED


def test_reset_token_recovers_from_a_stolen_passkey(client: TestClient) -> None:
    lost, stolen, new = (SoftAuthenticator(f"cred-{n}") for n in "abc")
    _, handle = register(client, lost, setup_token())
    assert register(client, stolen, setup_token())[0].status_code == 200
    assert sorted(_credential_ids()) == sorted([lost.id, stolen.id])

    thief = anon_client(client.app)  # type: ignore[arg-type]
    thief.headers[CSRF_HEADER] = "1"
    assert login(thief, stolen, handle, 1).status_code == 200

    finish, new_handle = register(client, new, setup_token(reset_passkeys=True))
    assert finish.status_code == 200, finish.text
    assert new_handle == handle
    assert _credential_ids() == [new.id]
    assert thief.get("/api/auth/me").status_code == 401
    assert login(thief, stolen, handle, 2).status_code == 401
    assert login(client, lost, handle, 1).status_code == 401

    client.post("/api/auth/logout")
    assert login(client, new, handle, 1).status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_unverifiable_attestation_is_401_and_keeps_the_token(client: TestClient) -> None:
    # py_webauthn raises AttributeError on this android-safetynet statement.
    token = setup_token()
    body = client.post("/api/auth/register/begin", json={"setupToken": token}).json()
    credential = SoftAuthenticator().register(
        challenge=body["options"]["challenge"],
        origin=ORIGIN,
        rp_id=RP_ID,
        fmt="android-safetynet",
        att_stmt={"ver": "1", "response": 5},
    )
    finish = client.post(
        "/api/auth/register/finish",
        json={"flowId": body["flowId"], "setupToken": token, "credential": credential},
    )
    assert finish.status_code == 401
    assert finish.json() == FAILED
    passkey = SoftAuthenticator()
    assert register(client, passkey, token)[0].status_code == 200
    assert _credential_ids() == [passkey.id]


def test_reset_with_an_unusable_key_keeps_the_passkeys(client: TestClient) -> None:
    # An EC2 key labelled RS256 would fail every login; it must not replace the working ones.
    kept = SoftAuthenticator()
    _, handle = register(client, kept, setup_token())
    unusable = cbor2.loads(SoftAuthenticator("cred-x")._cose_key(-7)) | {3: -257}
    finish, _ = register(
        client,
        SoftAuthenticator("cred-x"),
        setup_token(reset_passkeys=True),
        cose_key=cbor2.dumps(unusable),
    )
    assert finish.status_code == 401
    assert finish.json() == FAILED
    assert _credential_ids() == [kept.id]
    client.post("/api/auth/logout")
    assert login(client, kept, handle, 1).status_code == 200


def _login_with_id(client: TestClient, credential_id: str) -> tuple[Any, bool]:
    """Finish a login as an unknown credential id; returns the response and whether the
    credential table was queried."""
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    begin = client.post("/api/auth/login/begin").json()
    credential = SoftAuthenticator().authenticate(
        challenge=begin["options"]["challenge"],
        origin=ORIGIN,
        rp_id=RP_ID,
        user_handle=b"h" * 32,
        sign_count=1,
    )
    credential["id"] = credential["rawId"] = credential_id
    event.listen(get_engine(), "before_cursor_execute", record)
    try:
        response = client.post(
            "/api/auth/login/finish", json={"flowId": begin["flowId"], "credential": credential}
        )
    finally:
        event.remove(get_engine(), "before_cursor_execute", record)
    return response, any("core_credential" in s for s in statements)


def test_login_refuses_an_over_long_credential_id_before_any_lookup(client: TestClient) -> None:
    response, looked_up = _login_with_id(client, SoftAuthenticator(id_length=1024).id)
    assert response.status_code == 401
    assert response.json() == FAILED
    assert not looked_up


def test_login_credential_id_length_limit_is_1364_chars(client: TestClient) -> None:
    # 1023 bytes is 1364 base64url characters.
    for length, expect_lookup in ((1365, False), (1364, True)):
        response, looked_up = _login_with_id(client, "A" * length)
        assert response.status_code == 401
        assert response.json() == FAILED
        assert looked_up is expect_lookup, length


def test_a_1023_byte_credential_id_registers_and_logs_in(client: TestClient) -> None:
    passkey = SoftAuthenticator(id_length=1023)
    finish, handle = register(client, passkey, setup_token())
    assert finish.status_code == 200, finish.text
    client.post("/api/auth/logout")
    assert login(client, passkey, handle, 1).status_code == 200


def _stored() -> CoreCredential:
    with Session(get_engine()) as db:
        return db.exec(select(CoreCredential)).one()


def test_registration_stores_known_transports_and_the_sign_count(client: TestClient) -> None:
    passkey = SoftAuthenticator()
    finish, handle = register(
        client, passkey, setup_token(), transports=("usb", "bogus"), sign_count=5
    )
    assert finish.status_code == 200, finish.text
    assert _stored().sign_count == 5
    begin = client.post("/api/auth/register/begin", json={"setupToken": setup_token()})
    assert begin.json()["options"]["excludeCredentials"] == [
        {"id": passkey.id, "type": "public-key", "transports": ["usb"]}
    ]
    client.post("/api/auth/logout")
    assert login(client, passkey, handle, 5).status_code == 401
    assert login(client, passkey, handle, 6).status_code == 200


def test_login_refreshes_the_backup_state(client: TestClient) -> None:
    _, handle = register(client, SoftAuthenticator(backed_up=False), setup_token())
    assert (_stored().credential_backed_up, _stored().credential_device_type) == (
        False,
        "single_device",
    )
    assert login(client, SoftAuthenticator(backed_up=True), handle, 1).status_code == 200
    assert (_stored().credential_backed_up, _stored().credential_device_type) == (
        True,
        "multi_device",
    )


SURROGATE = "\ud800"


def _post_raw(client: TestClient, path: str, body: dict[str, Any]) -> Any:
    """POST raw JSON (json.dumps writes a lone surrogate as the escape \\ud800), reporting a server
    error as a 500 instead of raising it."""
    raw = TestClient(client.app, base_url=str(client.base_url), raise_server_exceptions=False)
    raw.cookies = client.cookies
    headers = {"Content-Type": "application/json", CSRF_HEADER: "1"}
    return raw.post(path, content=json.dumps(body), headers=headers)


@pytest.mark.parametrize("token", [SURROGATE, "é", "a b", "a+b/c"])
def test_register_begin_refuses_a_setup_token_outside_base64url(
    client: TestClient, token: str
) -> None:
    response = _post_raw(client, "/api/auth/register/begin", {"setupToken": token})
    assert response.status_code == 422, response.text
    assert client.post("/api/auth/register/begin", json={"setupToken": ""}).status_code == 403


def _register_body(client: TestClient, token: str) -> dict[str, Any]:
    body = client.post("/api/auth/register/begin", json={"setupToken": token}).json()
    credential = SoftAuthenticator().register(
        challenge=body["options"]["challenge"], origin=ORIGIN, rp_id=RP_ID
    )
    return {"flowId": body["flowId"], "setupToken": token, "credential": credential}


HOSTILE_REGISTER = {
    "setup_token": lambda b: b.update(setupToken=SURROGATE),
    "flow_id": lambda b: b.update(flowId=b["flowId"] + SURROGATE),
    "id": lambda b: b["credential"].update(id=SURROGATE),
    "raw_id": lambda b: b["credential"].update(rawId=SURROGATE),
    "id_and_raw_id": lambda b: b["credential"].update(id=SURROGATE, rawId=SURROGATE),
    "attachment": lambda b: b["credential"].update(authenticatorAttachment=SURROGATE),
    "extensions": lambda b: b["credential"].update(clientExtensionResults={"x": [SURROGATE]}),
    "client_data": lambda b: b["credential"]["response"].update(clientDataJSON=SURROGATE),
    "attestation": lambda b: b["credential"]["response"].update(attestationObject=SURROGATE),
    "public_key": lambda b: b["credential"]["response"].update(publicKey=SURROGATE),
    "transports": lambda b: b["credential"]["response"].update(transports=["usb", SURROGATE]),
}


@pytest.mark.parametrize("mutate", HOSTILE_REGISTER.values(), ids=HOSTILE_REGISTER)
def test_register_finish_refuses_a_lone_surrogate(client: TestClient, mutate: Any) -> None:
    body = _register_body(client, setup_token())
    mutate(body)
    response = _post_raw(client, "/api/auth/register/finish", body)
    assert response.status_code == 422, response.text
    assert _credential_ids() == []


def _login_body(client: TestClient) -> dict[str, Any]:
    passkey = SoftAuthenticator()
    _, handle = register(client, passkey, setup_token())
    client.post("/api/auth/logout")
    begin = client.post("/api/auth/login/begin").json()
    credential = passkey.authenticate(
        challenge=begin["options"]["challenge"],
        origin=ORIGIN,
        rp_id=RP_ID,
        user_handle=handle,
        sign_count=1,
    )
    return {"flowId": begin["flowId"], "credential": credential}


HOSTILE_LOGIN_SURROGATE = {
    "flow_id": lambda b: b.update(flowId=b["flowId"] + SURROGATE),
    "id": lambda b: b["credential"].update(id=SURROGATE),
    "raw_id": lambda b: b["credential"].update(rawId=SURROGATE),
    "id_and_raw_id": lambda b: b["credential"].update(id=SURROGATE, rawId=SURROGATE),
    "attachment": lambda b: b["credential"].update(authenticatorAttachment=SURROGATE),
    "extensions": lambda b: b["credential"].update(clientExtensionResults={SURROGATE: 1}),
    "user_handle": lambda b: b["credential"]["response"].update(userHandle=SURROGATE),
    "client_data": lambda b: b["credential"]["response"].update(clientDataJSON=SURROGATE),
    "authenticator_data": lambda b: b["credential"]["response"].update(authenticatorData=SURROGATE),
    "signature": lambda b: b["credential"]["response"].update(signature=SURROGATE),
}


@pytest.mark.parametrize("mutate", HOSTILE_LOGIN_SURROGATE.values(), ids=HOSTILE_LOGIN_SURROGATE)
def test_login_finish_refuses_a_lone_surrogate(client: TestClient, mutate: Any) -> None:
    body = _login_body(client)
    mutate(body)
    response = _post_raw(client, "/api/auth/login/finish", body)
    assert response.status_code == 422, response.text
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("value", ["é", "a+b", "a/b", "a=", "a.b"])
@pytest.mark.parametrize("field", ["id", "rawId", "userHandle"])
def test_login_finish_refuses_ids_outside_base64url(
    client: TestClient, field: str, value: str
) -> None:
    body = _login_body(client)
    target = body["credential"]["response"] if field == "userHandle" else body["credential"]
    target[field] = value
    response = _post_raw(client, "/api/auth/login/finish", body)
    assert response.status_code == 422, response.text
    assert client.get("/api/auth/me").status_code == 401
