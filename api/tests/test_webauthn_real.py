"""PyWebAuthnVerifier cases that need real CBOR, beyond the shared contract."""

import hashlib
import json
import logging
import secrets
import struct
from typing import Any

import cbor2
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from lifeboard.core import webauthn
from lifeboard.core.auth import b64url
from lifeboard.core.webauthn import (
    SUPPORTED_PUB_KEY_ALGS,
    AuthenticationResponseJSON,
    PyWebAuthnVerifier,
    RegistrationResponseJSON,
    VerifiedRegistration,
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


def _ec2_key(curve: ec.EllipticCurve, alg: int, crv: int) -> bytes:
    numbers = ec.generate_private_key(curve).public_key().public_numbers()
    size = (curve.key_size + 7) // 8
    x, y = numbers.x.to_bytes(size), numbers.y.to_bytes(size)
    return cbor2.dumps({1: 2, 3: alg, -1: crv, -2: x, -3: y})


def _rsa_key(n: int, alg: int = -257, e: int = 65537) -> bytes:
    return cbor2.dumps({1: 3, 3: alg, -1: n.to_bytes((n.bit_length() + 7) // 8), -2: e.to_bytes(3)})


def _rsa_modulus(bits: int) -> int:
    return rsa.generate_private_key(65537, bits).public_key().public_numbers().n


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
    # Keys py_webauthn loads but that can never verify a login.
    "ec2_labelled_rs256": _attestation(_ec2_key(ec.SECP256R1(), -257, 1)),
    "rsa_labelled_es256": _attestation(_rsa_key(_rsa_modulus(2048), alg=-7)),
    "ec2_p384_labelled_es256": _attestation(_ec2_key(ec.SECP384R1(), -7, 2)),
    "rsa_1024": _attestation(_rsa_key(_rsa_modulus(1024))),
    "rsa_128": _attestation(_rsa_key(2**127 + 1)),
    # py_webauthn raises AttributeError on these two.
    "safetynet_response_int": _attestation(
        AUTHENTICATOR._cose_key(-7), "android-safetynet", {"ver": "1", "response": 5}
    ),
    "safetynet_header_x5c_list": _attestation(
        AUTHENTICATOR._cose_key(-7), "android-safetynet", {"ver": "1", "response": b"W10.e30.eA"}
    ),
    # Nesting far past the recursion limit: cbor2 refuses it without crashing.
    "attestation_deep_cbor": b64url(b"\x81" * 100_000 + b"\x01"),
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


def test_an_unexpected_library_error_is_logged_by_type_at_debug(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Any anonymous caller can trigger it, so it must not fill the log at WARNING.
    # Let the format through, so the library's AttributeError is what gets wrapped.
    monkeypatch.setattr(webauthn, "ATTESTATION_FORMATS", ("android-safetynet",))
    challenge = secrets.token_bytes(32)
    raw = AUTHENTICATOR.register(challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID)
    raw["response"]["attestationObject"] = REJECTS["safetynet_response_int"]
    with (
        caplog.at_level(logging.DEBUG, logger="lifeboard.core.webauthn"),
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
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.DEBUG, "webauthn verification raised AttributeError")
    ]


def test_a_library_rejection_is_logged_at_debug_only(caplog: pytest.LogCaptureFixture) -> None:
    raw = AUTHENTICATOR.register(challenge=b64url(b"x" * 32), origin=ORIGIN, rp_id=RP_ID)
    with (
        caplog.at_level(logging.DEBUG, logger="lifeboard.core.webauthn"),
        pytest.raises(WebAuthnError),
    ):
        PyWebAuthnVerifier().verify_registration(
            RegistrationResponseJSON.model_validate(raw),
            expected_challenge=b"y" * 32,  # not the challenge that was signed
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
        )
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.DEBUG, "webauthn verification raised InvalidRegistrationResponse")
    ]


def _verify(passkey: SoftAuthenticator, **kwargs: Any) -> VerifiedRegistration:
    challenge = secrets.token_bytes(32)
    raw = passkey.register(challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID, **kwargs)
    return PyWebAuthnVerifier().verify_registration(
        RegistrationResponseJSON.model_validate(raw),
        expected_challenge=challenge,
        expected_origin=ORIGIN,
        expected_rp_id=RP_ID,
        require_user_verification=True,
        supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
    )


def test_registration_accepts_a_2048_bit_rsa_key() -> None:
    key = _rsa_key(_rsa_modulus(2048))
    assert _verify(AUTHENTICATOR, cose_key=key).public_key == key


def test_registration_accepts_a_1023_byte_credential_id() -> None:
    passkey = SoftAuthenticator(id_length=1023)
    assert _verify(passkey).credential_id == passkey.id


def test_registration_rejects_a_1024_byte_credential_id() -> None:
    with pytest.raises(WebAuthnError):
        _verify(SoftAuthenticator(id_length=1024))


def _hostile_login(**fields: Any) -> dict[str, Any]:
    challenge = b64url(secrets.token_bytes(32))
    raw = AUTHENTICATOR.authenticate(
        challenge=challenge, origin=ORIGIN, rp_id=RP_ID, user_handle=b"h" * 32, sign_count=1
    )
    raw["response"].update(fields)
    return raw


def _cd(data: dict[str, Any]) -> str:
    return b64url(json.dumps(data).encode())


HOSTILE_LOGIN = {
    "user_handle_not_base64url": {"userHandle": "A"},  # the request model refuses "é" first
    "client_data_fields_not_strings": {
        "clientDataJSON": _cd({"type": 1, "challenge": 1, "origin": 1})
    },
    "client_data_challenge_not_ascii": {
        "clientDataJSON": _cd({"type": "webauthn.get", "challenge": "é", "origin": ORIGIN})
    },
}


@pytest.mark.parametrize("fields", HOSTILE_LOGIN.values(), ids=HOSTILE_LOGIN)
def test_login_rejects_hostile_fields_as_webauthn_error(fields: dict[str, Any]) -> None:
    with pytest.raises(WebAuthnError):
        PyWebAuthnVerifier().verify_authentication(
            AuthenticationResponseJSON.model_validate(_hostile_login(**fields)),
            expected_challenge=secrets.token_bytes(32),
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            expected_user_handle=b"h" * 32,
            public_key=AUTHENTICATOR._cose_key(-7),
            current_sign_count=0,
        )


DEEP_CBOR = b"\x81" * 100_000 + b"\x01"


@pytest.mark.parametrize(
    "fields",
    [
        {"clientDataJSON": b64url(b"[" * 100_000)},  # json.loads hits RecursionError
        # Flags UP | UV | ED: the extensions are CBOR, here nested past the recursion limit.
        {
            "authenticatorData": b64url(
                hashlib.sha256(RP_ID.encode()).digest()
                + bytes([UP | UV | 0x80])
                + struct.pack(">I", 2)
                + DEEP_CBOR
            )
        },
    ],
    ids=["client_data", "authenticator_data_extensions"],
)
def test_login_rejects_deep_nesting_as_webauthn_error(fields: dict[str, Any]) -> None:
    challenge = secrets.token_bytes(32)
    raw = AUTHENTICATOR.authenticate(
        challenge=b64url(challenge), origin=ORIGIN, rp_id=RP_ID, user_handle=b"h" * 32, sign_count=1
    )
    raw["response"].update(fields)
    with pytest.raises(WebAuthnError):
        PyWebAuthnVerifier().verify_authentication(
            AuthenticationResponseJSON.model_validate(raw),
            expected_challenge=challenge,
            expected_origin=ORIGIN,
            expected_rp_id=RP_ID,
            require_user_verification=True,
            expected_user_handle=b"h" * 32,
            public_key=AUTHENTICATOR._cose_key(-7),
            current_sign_count=0,
        )


def _nested(depth: int, leaf: Any) -> Any:
    value = leaf
    for _ in range(depth):
        value = [value]
    return {"x": value}


@pytest.mark.parametrize("leaf", ["ok", "\ud800"])
def test_request_model_surrogate_check_survives_any_depth(leaf: str) -> None:
    # Models validated outside the HTTP path skip JsonBodyMiddleware's depth cap.
    raw = AUTHENTICATOR.authenticate(
        challenge="AA", origin=ORIGIN, rp_id=RP_ID, user_handle=b"h" * 32, sign_count=1
    )
    raw["clientExtensionResults"] = _nested(100_000, leaf)
    if leaf == "ok":
        AuthenticationResponseJSON.model_validate(raw)
    else:
        with pytest.raises(ValueError, match="valid Unicode"):
            AuthenticationResponseJSON.model_validate(raw)
