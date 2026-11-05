"""WebAuthn verification behind an interface, plus the W3C JSON wire models.

Binary fields are base64url strings. The real verifier (py_webauthn) is not approved yet, so the
default reports passkeys as unavailable.

Adapter mapping for py_webauthn 3.0.1 (verify_registration_response /
verify_authentication_response); it must also pass tests/test_webauthn_contract.py:
- credential: pass ``credential.model_dump(by_alias=True, exclude_none=True)``.
- Pass ``require_user_verification`` and ``supported_pub_key_algs`` through; on login pass
  ``public_key`` as ``credential_public_key`` and ``current_sign_count`` as
  ``credential_current_sign_count`` (the library rejects a counter that does not increase).
- The library has no ``expected_user_handle``: compare ``response.user_handle`` (base64url) with
  it yourself, rejecting a missing one.
- VerifiedRegistration: ``credential_id`` bytes -> base64url str; ``credential_public_key`` ->
  ``public_key``; ``credential_device_type.value``; ``transports`` from the client response
  (the library does not return them), filtered to ``Transport``.
- VerifiedAuthentication: ``credential_device_type.value``.
- Map every ``webauthn.helpers.exceptions.WebAuthnException`` subclass to ``WebAuthnError``.

Real wiring: start from the reviewer's validated reference adapter and runner, kept outside the
repo (see the M2 notes).
"""

import hmac
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, get_args

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from webauthn import verify_authentication_response, verify_registration_response
from webauthn.helpers import (
    base64url_to_bytes,
    bytes_to_base64url,
    decode_credential_public_key,
    decoded_public_key_to_cryptography,
)
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.exceptions import WebAuthnException

# COSE algorithm ids we advertise and accept: ES256, RS256.
ES256, RS256 = -7, -257
SUPPORTED_PUB_KEY_ALGS = (ES256, RS256)

Transport = Literal["ble", "cable", "hybrid", "internal", "nfc", "smart-card", "usb"]
DeviceType = Literal["single_device", "multi_device"]


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class AuthenticatorAttestationResponseJSON(CamelModel):
    client_data_json: str = Field(alias="clientDataJSON")
    attestation_object: str
    authenticator_data: str | None = None
    transports: list[str] | None = None
    public_key_algorithm: int | None = None
    public_key: str | None = None


class AuthenticatorAssertionResponseJSON(CamelModel):
    client_data_json: str = Field(alias="clientDataJSON")
    authenticator_data: str
    signature: str
    user_handle: str | None = None


class RegistrationResponseJSON(CamelModel):
    id: str
    raw_id: str
    response: AuthenticatorAttestationResponseJSON
    authenticator_attachment: str | None = None
    client_extension_results: dict[str, Any] = {}
    type: Literal["public-key"]


class AuthenticationResponseJSON(CamelModel):
    id: str
    raw_id: str
    response: AuthenticatorAssertionResponseJSON
    authenticator_attachment: str | None = None
    client_extension_results: dict[str, Any] = {}
    type: Literal["public-key"]


RegistrationCredential = RegistrationResponseJSON
AuthenticationCredential = AuthenticationResponseJSON


class PublicKeyCredentialRpEntity(CamelModel):
    id: str
    name: str


class PublicKeyCredentialUserEntityJSON(CamelModel):
    id: str
    name: str
    display_name: str


class PublicKeyCredentialParameters(CamelModel):
    type: Literal["public-key"] = "public-key"
    alg: int


class PublicKeyCredentialDescriptorJSON(CamelModel):
    id: str
    type: Literal["public-key"] = "public-key"
    transports: list[Transport] = []


class AuthenticatorSelectionCriteria(CamelModel):
    resident_key: Literal["discouraged", "preferred", "required"]
    require_resident_key: bool
    user_verification: Literal["discouraged", "preferred", "required"]


class PublicKeyCredentialCreationOptionsJSON(CamelModel):
    rp: PublicKeyCredentialRpEntity
    user: PublicKeyCredentialUserEntityJSON
    challenge: str
    pub_key_cred_params: list[PublicKeyCredentialParameters]
    timeout: int
    exclude_credentials: list[PublicKeyCredentialDescriptorJSON]
    authenticator_selection: AuthenticatorSelectionCriteria
    attestation: Literal["none", "indirect", "direct", "enterprise"] = "none"


class PublicKeyCredentialRequestOptionsJSON(CamelModel):
    challenge: str
    timeout: int
    rp_id: str
    allow_credentials: list[PublicKeyCredentialDescriptorJSON]
    user_verification: Literal["discouraged", "preferred", "required"]


class WebAuthnError(Exception):
    """Verification failed."""


@dataclass
class VerifiedRegistration:
    credential_id: str  # base64url
    public_key: bytes
    sign_count: int
    transports: list[Transport]
    aaguid: str
    credential_device_type: DeviceType
    credential_backed_up: bool
    user_verified: bool


@dataclass
class VerifiedAuthentication:
    new_sign_count: int
    credential_backed_up: bool
    credential_device_type: DeviceType
    user_verified: bool


class WebAuthnVerifier(Protocol):
    """Shaped after py_webauthn's verify_*_response. Implementations must check id == rawId, the
    clientData type, challenge and origin, the rp_id hash, user presence, and user verification
    when required. On registration they must reject an algorithm outside supported_pub_key_algs.
    On login they must check the signature under public_key, reject a sign count that does not
    increase past current_sign_count (0/0 means no counter), and check the response's
    userHandle against expected_user_handle when it is given."""

    def verify_registration(
        self,
        credential: RegistrationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
        require_user_verification: bool,
        supported_pub_key_algs: Sequence[int],
    ) -> VerifiedRegistration: ...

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
    ) -> VerifiedAuthentication: ...


# py_webauthn lets some parse errors on hostile input escape unwrapped (a malformed COSE key or
# x5c certificate raises TypeError, KeyError or ValueError); all of them are a failed check.
_REJECTED = (WebAuthnException, ValueError, KeyError, TypeError)


class PyWebAuthnVerifier:
    """WebAuthnVerifier backed by py_webauthn."""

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
        algs = [COSEAlgorithmIdentifier(a) for a in supported_pub_key_algs]
        try:
            verified = verify_registration_response(
                credential=credential.model_dump(by_alias=True, exclude_none=True),
                expected_challenge=expected_challenge,
                expected_origin=expected_origin,
                expected_rp_id=expected_rp_id,
                require_user_verification=require_user_verification,
                supported_pub_key_algs=algs,
            )
            # "none" attestation signs nothing, so the library never loads the key: refuse one
            # that could never verify a login.
            decoded_public_key_to_cryptography(
                decode_credential_public_key(verified.credential_public_key)
            )
        except _REJECTED as e:
            raise WebAuthnError(str(e)) from e
        known = get_args(Transport)
        return VerifiedRegistration(
            credential_id=bytes_to_base64url(verified.credential_id),
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
            # The library does not return transports; they come from the client.
            transports=[t for t in credential.response.transports or [] if t in known],
            aaguid=verified.aaguid,
            credential_device_type=verified.credential_device_type.value,
            credential_backed_up=verified.credential_backed_up,
            user_verified=verified.user_verified,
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
        try:
            # The library has no expected_user_handle.
            handle = credential.response.user_handle
            if expected_user_handle is not None and (
                handle is None
                or not hmac.compare_digest(base64url_to_bytes(handle), expected_user_handle)
            ):
                raise WebAuthnError("user handle mismatch")
            verified = verify_authentication_response(
                credential=credential.model_dump(by_alias=True, exclude_none=True),
                expected_challenge=expected_challenge,
                expected_origin=expected_origin,
                expected_rp_id=expected_rp_id,
                credential_public_key=public_key,
                credential_current_sign_count=current_sign_count,
                require_user_verification=require_user_verification,
            )
        except _REJECTED as e:
            raise WebAuthnError(str(e)) from e
        return VerifiedAuthentication(
            new_sign_count=verified.new_sign_count,
            credential_backed_up=verified.credential_backed_up,
            credential_device_type=verified.credential_device_type.value,
            user_verified=verified.user_verified,
        )


def get_webauthn() -> WebAuthnVerifier:
    """FastAPI dependency; tests override it."""
    return PyWebAuthnVerifier()
