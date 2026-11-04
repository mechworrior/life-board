"""WebAuthn verification behind an interface, plus the W3C JSON wire models.

Binary fields are base64url strings. The real verifier (py_webauthn) is not approved yet, so the
default reports passkeys as unavailable.
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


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
    transports: list[str] | None = None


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


class WebAuthnUnavailable(WebAuthnError):
    """No verifier is configured."""


@dataclass
class VerifiedRegistration:
    credential_id: str  # base64url
    public_key: bytes
    sign_count: int
    transports: list[str]


class WebAuthnVerifier(Protocol):
    def verify_registration(
        self,
        credential: RegistrationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
    ) -> VerifiedRegistration: ...

    def verify_authentication(
        self,
        credential: AuthenticationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
        public_key: bytes,
        current_sign_count: int,
    ) -> int: ...


class UnavailableWebAuthn:
    def verify_registration(
        self,
        credential: RegistrationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
    ) -> VerifiedRegistration:
        raise WebAuthnUnavailable

    def verify_authentication(
        self,
        credential: AuthenticationCredential,
        *,
        expected_challenge: bytes,
        expected_origin: str,
        expected_rp_id: str,
        public_key: bytes,
        current_sign_count: int,
    ) -> int:
        raise WebAuthnUnavailable


def get_webauthn() -> WebAuthnVerifier:
    """FastAPI dependency; tests override it."""
    return UnavailableWebAuthn()
