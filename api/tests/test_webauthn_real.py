"""PyWebAuthnVerifier cases that need real CBOR, beyond the shared contract."""

import hashlib
import logging
import secrets
import struct
from typing import Any

import cbor2
import pytest

from lifeboard.core import webauthn
from lifeboard.core.auth import b64url
from lifeboard.core.webauthn import (
    SUPPORTED_PUB_KEY_ALGS,
    PyWebAuthnVerifier,
    RegistrationResponseJSON,
    WebAuthnError,
)
from tests.soft_authenticator import AT, SOFT_AAGUID, UP, UV, SoftAuthenticator

ORIGIN = "https://life.example"
RP_ID = "life.example"
AUTHENTICATOR = SoftAuthenticator()


def _attestation(cose_key: bytes, fmt: str = "none", statement: Any = None) -> str:
    raw_id = AUTHENTICATOR.raw_id
    auth_data = (
        hashlib.sha256(RP_ID.encode()).digest()
        + bytes([UP | UV | AT])
        + struct.pack(">I", 0)
        + SOFT_AAGUID
        + struct.pack(">H", len(raw_id))
        + raw_id
        + cose_key
    )
    return b64url(cbor2.dumps({"fmt": fmt, "attStmt": statement or {}, "authData": auth_data}))


def _ec2(x: Any, y: Any) -> bytes:
    return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: x, -3: y})


# py_webauthn raises TypeError/KeyError/ValueError on some of these, and accepts the
# unusable keys under "none" attestation (nothing is signed at registration).
REJECTS = {
    "cose_key_not_a_map": _attestation(cbor2.dumps(5)),
    "cose_key_empty": _attestation(cbor2.dumps({})),
    "cose_key_x_too_short": _attestation(_ec2(b"\x01", b"\x02")),
    "cose_key_not_on_curve": _attestation(_ec2(b"\x01" * 32, b"\x02" * 32)),
    "cose_key_x_is_text": _attestation(_ec2("x", "y")),
    "packed_x5c_garbage": _attestation(
        AUTHENTICATOR._cose_key(-7), "packed", {"alg": -7, "sig": b"x", "x5c": [b"garbage"]}
    ),
    # py_webauthn raises AttributeError on these two.
    "safetynet_response_int": _attestation(
        AUTHENTICATOR._cose_key(-7), "android-safetynet", {"ver": "1", "response": 5}
    ),
    "safetynet_header_x5c_list": _attestation(
        AUTHENTICATOR._cose_key(-7), "android-safetynet", {"ver": "1", "response": b"W10.e30.eA"}
    ),
}


@pytest.mark.parametrize("attestation", REJECTS.values(), ids=REJECTS)
def test_registration_rejects_a_bad_key_or_statement(attestation: str) -> None:
    challenge = secrets.token_bytes(32)
    raw = AUTHENTICATOR.register(challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID)
    raw["response"]["attestationObject"] = attestation
    with pytest.raises(WebAuthnError):
        PyWebAuthnVerifier().verify_registration(
            RegistrationResponseJSON.model_validate(raw),
            expected_challenge=challenge,
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
        )


def test_registration_returns_the_cose_key_and_aaguid() -> None:
    challenge = secrets.token_bytes(32)
    raw = AUTHENTICATOR.register(challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID)
    verified = PyWebAuthnVerifier().verify_registration(
        RegistrationResponseJSON.model_validate(raw),
        expected_challenge=challenge,
        expected_origin=ORIGIN,
        expected_rp_id=RP_ID,
        require_user_verification=True,
        supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
    )
    assert verified.credential_id == AUTHENTICATOR.id
    assert verified.public_key == AUTHENTICATOR._cose_key(-7)
    assert verified.aaguid == "00000000-0000-0000-0000-000000000001"
    assert verified.transports == ["internal", "hybrid"]
    assert verified.credential_device_type == "multi_device"
    assert verified.credential_backed_up is True


GARBAGE_STATEMENT = {"ver": "2.0", "alg": -7, "sig": b"x", "x5c": [b"x"], "certInfo": b"x"}


@pytest.mark.parametrize("fmt", ["tpm", "fido-u2f", "apple", "android-key", "android-safetynet"])
def test_registration_rejects_an_attestation_format_we_do_not_verify(fmt: str) -> None:
    challenge = secrets.token_bytes(32)
    raw = AUTHENTICATOR.register(
        challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID, fmt=fmt, att_stmt=GARBAGE_STATEMENT
    )
    with pytest.raises(WebAuthnError, match="unsupported attestation format"):
        PyWebAuthnVerifier().verify_registration(
            RegistrationResponseJSON.model_validate(raw),
            expected_challenge=challenge,
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
        )


def test_an_unexpected_library_error_is_logged_by_type_only(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Let the format through, so the library's AttributeError is what gets wrapped.
    monkeypatch.setattr(webauthn, "ATTESTATION_FORMATS", ("android-safetynet",))
    challenge = secrets.token_bytes(32)
    raw = AUTHENTICATOR.register(challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID)
    raw["response"]["attestationObject"] = REJECTS["safetynet_response_int"]
    with (
        caplog.at_level(logging.WARNING, logger="lifeboard.core.webauthn"),
        pytest.raises(WebAuthnError),
    ):
        PyWebAuthnVerifier().verify_registration(
            RegistrationResponseJSON.model_validate(raw),
            expected_challenge=challenge,
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
        )
    assert [r.getMessage() for r in caplog.records] == [
        "webauthn verification raised AttributeError"
    ]
