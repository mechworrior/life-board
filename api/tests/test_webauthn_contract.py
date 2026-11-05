"""Contract every WebAuthnVerifier must meet: the fake (with FakeAuthenticator) and the real
py_webauthn verifier (with SoftAuthenticator's real CBOR and signatures)."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from lifeboard.core.auth import b64url
from lifeboard.core.webauthn import (
    SUPPORTED_PUB_KEY_ALGS,
    AuthenticationResponseJSON,
    PyWebAuthnVerifier,
    RegistrationResponseJSON,
    VerifiedRegistration,
    WebAuthnError,
    WebAuthnVerifier,
)
from tests.fakes import FakeAuthenticator, FakeWebAuthn
from tests.soft_authenticator import SoftAuthenticator

ORIGIN = "https://life.example"
RP_ID = "life.example"


@dataclass
class Impl:
    verifier: Callable[[], WebAuthnVerifier]
    # (cred_id) -> register(...) / authenticate(...) with FakeAuthenticator's keyword arguments,
    # including the ones that produce invalid responses.
    authenticator: Callable[..., Any]


IMPLEMENTATIONS = [
    pytest.param(Impl(FakeWebAuthn, FakeAuthenticator), id="fake"),
    pytest.param(Impl(PyWebAuthnVerifier, SoftAuthenticator), id="real"),
]


@pytest.fixture(params=IMPLEMENTATIONS)
def impl(request: pytest.FixtureRequest) -> Impl:
    return request.param


def _register(
    impl: Impl, authenticator: Any, **overrides: Any
) -> tuple[VerifiedRegistration, bytes]:
    challenge = secrets.token_bytes(32)
    wire = {"challenge": b64url(challenge), "origin": ORIGIN, "rp_id": RP_ID}
    expected = {"expected_challenge": challenge, "expected_origin": ORIGIN, "expected_rp_id": RP_ID}
    for key, value in overrides.items():
        (expected if key.startswith("expected_") else wire)[key] = value
    credential = RegistrationResponseJSON.model_validate(authenticator.register(**wire))
    verified = impl.verifier().verify_registration(
        credential,
        require_user_verification=True,
        supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
        **expected,
    )
    return verified, challenge


def _authenticate(impl: Impl, verify: dict[str, Any] | None = None, **overrides: Any) -> Any:
    authenticator = impl.authenticator()
    registered, _ = _register(impl, authenticator)
    handle = b"h" * 32
    challenge = secrets.token_bytes(32)
    wire = {
        "challenge": b64url(challenge),
        "origin": ORIGIN,
        "rp_id": RP_ID,
        "user_handle": handle,
        "sign_count": 1,
    }
    expected = {
        "expected_challenge": challenge,
        "expected_origin": ORIGIN,
        "expected_rp_id": RP_ID,
        "expected_user_handle": handle,
    }
    for key, value in overrides.items():
        (expected if key.startswith("expected_") else wire)[key] = value
    credential = AuthenticationResponseJSON.model_validate(authenticator.authenticate(**wire))
    kwargs = {"public_key": registered.public_key, "current_sign_count": registered.sign_count}
    return impl.verifier().verify_authentication(
        credential, require_user_verification=True, **expected, **kwargs | (verify or {})
    )


def test_valid_registration_passes(impl: Impl) -> None:
    verified, _ = _register(impl, impl.authenticator())
    assert verified.credential_id
    assert verified.public_key
    assert verified.user_verified is True
    assert verified.credential_device_type in ("single_device", "multi_device")
    assert isinstance(verified.credential_backed_up, bool)
    assert isinstance(verified.aaguid, str)


def test_valid_authentication_passes(impl: Impl) -> None:
    verified = _authenticate(impl)
    assert verified.new_sign_count == 1
    assert verified.user_verified is True


REGISTRATION_REJECTS = {
    "wrong_challenge": {"expected_challenge": b"x" * 32},
    "wrong_origin": {"origin": "https://evil.example"},
    "wrong_expected_origin": {"expected_origin": "https://evil.example"},
    "wrong_rp_id": {"rp_id": "evil.example"},
    "wrong_expected_rp_id": {"expected_rp_id": "evil.example"},
    "uv_absent": {"user_verified": False},
    "up_absent": {"user_present": False},
    "get_type": {"client_data_type": "webauthn.get"},
    "unsupported_alg": {"alg": -8},  # EdDSA, not advertised
    "id_not_raw_id": {"raw_id": "cred-other"},
    "cross_origin": {"cross_origin": True},  # e.g. from inside another site's iframe
}


@pytest.mark.parametrize("overrides", REGISTRATION_REJECTS.values(), ids=REGISTRATION_REJECTS)
def test_registration_rejects(impl: Impl, overrides: dict[str, Any]) -> None:
    with pytest.raises(WebAuthnError):
        _register(impl, impl.authenticator(), **overrides)


AUTHENTICATION_REJECTS = {
    "wrong_challenge": {"expected_challenge": b"x" * 32},
    "wrong_origin": {"origin": "https://evil.example"},
    "wrong_expected_origin": {"expected_origin": "https://evil.example"},
    "wrong_rp_id": {"rp_id": "evil.example"},
    "wrong_expected_rp_id": {"expected_rp_id": "evil.example"},
    "uv_absent": {"user_verified": False},
    "wrong_user_handle": {"user_handle": b"o" * 32},
    "missing_user_handle": {"user_handle": None},
    "up_absent": {"user_present": False},
    "create_type": {"client_data_type": "webauthn.create"},
    "bad_signature": {"bad_signature": True},
    "id_not_raw_id": {"raw_id": "cred-other"},
    "cross_origin": {"cross_origin": True},  # e.g. from inside another site's iframe
}


@pytest.mark.parametrize("overrides", AUTHENTICATION_REJECTS.values(), ids=AUTHENTICATION_REJECTS)
def test_authentication_rejects(impl: Impl, overrides: dict[str, Any]) -> None:
    with pytest.raises(WebAuthnError):
        _authenticate(impl, **overrides)


def test_authentication_rejects_another_credentials_key(impl: Impl) -> None:
    other, _ = _register(impl, impl.authenticator("cred-2"))
    with pytest.raises(WebAuthnError):
        _authenticate(impl, verify={"public_key": other.public_key})


@pytest.mark.parametrize(("current", "new"), [(5, 1), (5, 5), (1, 0)])
def test_authentication_rejects_a_sign_count_regression(impl: Impl, current: int, new: int) -> None:
    with pytest.raises(WebAuthnError):
        _authenticate(impl, verify={"current_sign_count": current}, sign_count=new)


@pytest.mark.parametrize(("current", "new"), [(0, 0), (5, 6)])
def test_authentication_accepts_a_counter_that_increases_or_is_absent(
    impl: Impl, current: int, new: int
) -> None:
    verified = _authenticate(impl, verify={"current_sign_count": current}, sign_count=new)
    assert verified.new_sign_count == new


# Hostile input must raise WebAuthnError (a 401), never anything that would become a 500.
MALFORMED_REGISTRATIONS = {
    "client_data_not_base64": {"clientDataJSON": "!!!"},
    "client_data_not_json": {"clientDataJSON": b64url(b"\xff\xfe")},
    "client_data_json_list": {"clientDataJSON": b64url(b"[]")},
    "attestation_not_cbor": {"attestationObject": b64url(b"\xff\xff\xff")},
    "attestation_empty": {"attestationObject": ""},
    "attestation_cbor_int": {"attestationObject": b64url(b"\x01")},
}


@pytest.mark.parametrize("response", MALFORMED_REGISTRATIONS.values(), ids=MALFORMED_REGISTRATIONS)
def test_registration_rejects_malformed_input(impl: Impl, response: dict[str, Any]) -> None:
    challenge = secrets.token_bytes(32)
    raw = impl.authenticator().register(challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID)
    raw["response"] |= response
    with pytest.raises(WebAuthnError):
        impl.verifier().verify_registration(
            RegistrationResponseJSON.model_validate(raw),
            expected_challenge=challenge,
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
        )


MALFORMED_AUTHENTICATIONS = {
    "authenticator_data_short": {"authenticatorData": b64url(b"\x00" * 5)},
    "authenticator_data_not_base64": {"authenticatorData": "@@@"},
    "client_data_not_json": {"clientDataJSON": b64url(b"\xff\xfe")},
    "signature_garbage": {"signature": b64url(b"\x00")},
    "signature_not_base64": {"signature": "@@@"},
    "user_handle_not_base64": {"userHandle": "A"},  # base64url characters, impossible length
}


@pytest.mark.parametrize(
    "response", MALFORMED_AUTHENTICATIONS.values(), ids=MALFORMED_AUTHENTICATIONS
)
def test_authentication_rejects_malformed_input(impl: Impl, response: dict[str, Any]) -> None:
    authenticator = impl.authenticator()
    registered, _ = _register(impl, authenticator)
    handle, challenge = b"h" * 32, secrets.token_bytes(32)
    raw = authenticator.authenticate(
        challenge=b64url(challenge),
        origin=ORIGIN,
        rp_id=RP_ID,
        user_handle=handle,
        sign_count=1,
    )
    raw["response"] |= response
    credential = AuthenticationResponseJSON.model_validate(raw)
    with pytest.raises(WebAuthnError):
        impl.verifier().verify_authentication(
            credential,
            expected_challenge=challenge,
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            expected_user_handle=handle,
            public_key=registered.public_key,
            current_sign_count=registered.sign_count,
        )


def test_registration_keeps_known_transports_and_the_sign_count(impl: Impl) -> None:
    transports = ("usb", "bogus", "internal")
    verified, _ = _register(impl, impl.authenticator(), transports=transports, sign_count=5)
    assert verified.transports == ["usb", "internal"]
    assert verified.sign_count == 5


@pytest.mark.parametrize("backed_up", [True, False])
def test_authentication_reports_the_current_backup_state(impl: Impl, backed_up: bool) -> None:
    registered, _ = _register(impl, impl.authenticator(backed_up=not backed_up))
    handle, challenge = b"h" * 32, secrets.token_bytes(32)
    raw = impl.authenticator(backed_up=backed_up).authenticate(
        challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID, user_handle=handle, sign_count=1
    )
    verified = impl.verifier().verify_authentication(
        AuthenticationResponseJSON.model_validate(raw),
        expected_challenge=challenge,
        expected_origin=ORIGIN,
        expected_rp_id=RP_ID,
        require_user_verification=True,
        expected_user_handle=handle,
        public_key=registered.public_key,
        current_sign_count=registered.sign_count,
    )
    assert verified.credential_backed_up is backed_up
    assert verified.credential_device_type == ("multi_device" if backed_up else "single_device")
