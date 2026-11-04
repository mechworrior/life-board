"""Contract every WebAuthnVerifier must meet. Add the real verifier, with a credential factory
that produces real attestations/assertions, to IMPLEMENTATIONS when it lands."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from lifeboard.core.auth import b64url
from lifeboard.core.webauthn import (
    SUPPORTED_PUB_KEY_ALGS,
    AuthenticationResponseJSON,
    RegistrationResponseJSON,
    VerifiedRegistration,
    WebAuthnError,
    WebAuthnVerifier,
)
from tests.fakes import FakeAuthenticator, FakeWebAuthn

ORIGIN = "https://life.example"
RP_ID = "life.example"


@dataclass
class Impl:
    verifier: Callable[[], WebAuthnVerifier]
    authenticator: Callable[[], Any]  # register(...) / authenticate(...) like FakeAuthenticator


IMPLEMENTATIONS = [pytest.param(Impl(FakeWebAuthn, FakeAuthenticator), id="fake")]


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


def _authenticate(impl: Impl, **overrides: Any) -> Any:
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
    return impl.verifier().verify_authentication(
        credential,
        require_user_verification=True,
        public_key=registered.public_key,
        current_sign_count=registered.sign_count,
        **expected,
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
}


@pytest.mark.parametrize("overrides", AUTHENTICATION_REJECTS.values(), ids=AUTHENTICATION_REJECTS)
def test_authentication_rejects(impl: Impl, overrides: dict[str, Any]) -> None:
    with pytest.raises(WebAuthnError):
        _authenticate(impl, **overrides)
