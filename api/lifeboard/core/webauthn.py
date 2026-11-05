"""WebAuthn verification behind an interface, plus the W3C JSON wire models.

Binary fields are base64url strings. ``get_webauthn`` returns ``PyWebAuthnVerifier``, which
adapts py_webauthn 3.0.1 (verify_registration_response / verify_authentication_response):
- The credential goes in as ``credential.model_dump(by_alias=True, exclude_none=True)``; the
  expected values, ``require_user_verification`` and ``supported_pub_key_algs`` pass through.
  On login ``public_key`` and ``current_sign_count`` become ``credential_public_key`` and
  ``credential_current_sign_count`` (the library rejects a counter that does not increase).
- The library has no ``expected_user_handle``, so the adapter compares ``userHandle`` itself
  and rejects a missing one.
- Registration also checks and loads the public key (kty, curve and RSA size must suit alg)
  and caps the credential id at 1023 bytes: "none" attestation signs nothing, so the library
  would accept a key that can never verify a login.
- ``credential_id`` is returned as base64url and ``transports`` come from the client response
  (the library does not return them), filtered to ``Transport``.
- The library parses ``crossOrigin`` but never checks it; the adapter rejects a ceremony run
  inside another origin's iframe.
- Only "none" and "packed" attestation are accepted (we ask for "none"); the other formats'
  parsers are refused before the library runs them.
- Every failure, including any exception the library lets escape on hostile input, is a
  ``WebAuthnError``, which the routes turn into a 401.

tests/test_webauthn_contract.py holds both this and the fake (tests/fakes.py) to one contract.
"""

import hmac
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel
from webauthn import verify_authentication_response, verify_registration_response
from webauthn.helpers import (
    base64url_to_bytes,
    bytes_to_base64url,
    decode_credential_public_key,
    decoded_public_key_to_cryptography,
    parse_cbor,
    parse_client_data_json,
)
from webauthn.helpers.cose import COSECRV, COSEAlgorithmIdentifier
from webauthn.helpers.decode_credential_public_key import (
    DecodedEC2PublicKey,
    DecodedRSAPublicKey,
)

# COSE algorithm ids we advertise and accept: ES256, RS256.
ES256, RS256 = -7, -257
SUPPORTED_PUB_KEY_ALGS = (ES256, RS256)
MIN_RSA_BITS = 2048
MAX_CREDENTIAL_ID_BYTES = 1023  # WebAuthn: ids are at most 1023 bytes

# We request attestation "none"; "packed" is what some authenticators send anyway.
ATTESTATION_FORMATS = ("none", "packed")

logger = logging.getLogger(__name__)

Transport = Literal["ble", "cable", "hybrid", "internal", "nfc", "smart-card", "usb"]
DeviceType = Literal["single_device", "multi_device"]


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


# Client ids and tokens: unpadded base64url. A lone surrogate fails the pattern too (422).
Base64Url = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]*$")]


def _encodable(value: Any) -> Any:
    """Refuse a lone surrogate anywhere in value: JSON allows one, UTF-8 cannot encode it.
    Iterative, so no nesting depth can make it raise RecursionError."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            try:
                item.encode()
            except UnicodeEncodeError:
                raise ValueError("must be valid Unicode text") from None
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return value


class RequestModel(CamelModel):
    """A client request body. No string in it, however nested, may hold a lone surrogate, so
    none can fail a later encode, hash or database bind (422 instead of a 500).

    JsonBodyMiddleware already refuses such bodies on the wire; this holds the guarantee for a
    model validated any other way (a non-JSON body FastAPI hands over as bytes is refused by
    the model before reaching this; a model built in code is checked here)."""

    @field_validator("*")
    @classmethod
    def _no_surrogates(cls, value: Any) -> Any:
        return _encodable(value)


class AuthenticatorAttestationResponseJSON(RequestModel):
    client_data_json: str = Field(alias="clientDataJSON")
    attestation_object: str
    authenticator_data: str | None = None
    transports: list[str] | None = None
    public_key_algorithm: int | None = None
    public_key: str | None = None


class AuthenticatorAssertionResponseJSON(RequestModel):
    client_data_json: str = Field(alias="clientDataJSON")
    authenticator_data: str
    signature: str
    user_handle: Base64Url | None = None


class RegistrationResponseJSON(RequestModel):
    id: Base64Url
    raw_id: Base64Url
    response: AuthenticatorAttestationResponseJSON
    authenticator_attachment: str | None = None
    client_extension_results: dict[str, Any] = {}
    type: Literal["public-key"]


class AuthenticationResponseJSON(RequestModel):
    id: Base64Url
    raw_id: Base64Url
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
    clientData type, challenge and origin, refuse crossOrigin, check the rp_id hash, user
    presence, and user verification when required. On registration they must reject an
    algorithm outside supported_pub_key_algs. On login they must check the signature under
    public_key, reject a sign count that does not increase past current_sign_count (0/0 means
    no counter), and check the response's userHandle against expected_user_handle when it is
    given."""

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


def _rejected(e: Exception) -> WebAuthnError:
    """Wrap a failure. py_webauthn lets parse errors on hostile input escape unwrapped
    (TypeError, KeyError, ValueError, AttributeError, ...); all of them are a failed check.
    Logs only the exception type, never the credential, at DEBUG: any anonymous caller can
    trigger these."""
    logger.debug("webauthn verification raised %s", type(e).__name__)
    return WebAuthnError(str(e))


def _check_usable(credential_id: bytes, public_key: bytes) -> None:
    """Refuse a credential no login could use. Registering one with a reset token would delete
    every working passkey and leave only this one, locking the owner out."""
    if len(credential_id) > MAX_CREDENTIAL_ID_BYTES:
        raise WebAuthnError("credential id too long")
    key = decode_credential_public_key(public_key)
    if isinstance(key, DecodedEC2PublicKey):
        usable = key.alg == ES256 and key.crv == COSECRV.P256
    elif isinstance(key, DecodedRSAPublicKey):
        usable = key.alg == RS256 and int.from_bytes(key.n).bit_length() >= MIN_RSA_BITS
    else:
        usable = False
    if not usable:
        raise WebAuthnError("unusable public key")
    decoded_public_key_to_cryptography(key)


def _check_same_origin(client_data_json: str) -> None:
    if parse_client_data_json(base64url_to_bytes(client_data_json)).cross_origin:
        raise WebAuthnError("cross-origin ceremony")


def _check_attestation_format(attestation_object: str) -> None:
    attestation = parse_cbor(base64url_to_bytes(attestation_object))
    fmt = attestation.get("fmt") if isinstance(attestation, dict) else None
    if fmt not in ATTESTATION_FORMATS:
        raise WebAuthnError("unsupported attestation format")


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
            _check_same_origin(credential.response.client_data_json)
            _check_attestation_format(credential.response.attestation_object)
            verified = verify_registration_response(
                credential=credential.model_dump(by_alias=True, exclude_none=True),
                expected_challenge=expected_challenge,
                expected_origin=expected_origin,
                expected_rp_id=expected_rp_id,
                require_user_verification=require_user_verification,
                supported_pub_key_algs=algs,
            )
            # "none" attestation signs nothing, so the library never loads the key.
            _check_usable(verified.credential_id, verified.credential_public_key)
        except WebAuthnError:
            raise
        except Exception as e:
            raise _rejected(e) from e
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
            _check_same_origin(credential.response.client_data_json)
            verified = verify_authentication_response(
                credential=credential.model_dump(by_alias=True, exclude_none=True),
                expected_challenge=expected_challenge,
                expected_origin=expected_origin,
                expected_rp_id=expected_rp_id,
                credential_public_key=public_key,
                credential_current_sign_count=current_sign_count,
                require_user_verification=require_user_verification,
            )
        except WebAuthnError:
            raise
        except Exception as e:
            raise _rejected(e) from e
        return VerifiedAuthentication(
            new_sign_count=verified.new_sign_count,
            credential_backed_up=verified.credential_backed_up,
            credential_device_type=verified.credential_device_type.value,
            user_verified=verified.user_verified,
        )


def get_webauthn() -> WebAuthnVerifier:
    """FastAPI dependency; tests override it."""
    return PyWebAuthnVerifier()
