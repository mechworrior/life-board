"""A software passkey emitting real WebAuthn output (CBOR attestation, binary authenticator data,
ES256/EdDSA signatures) for the real verifier. Same keyword arguments as FakeAuthenticator."""

import hashlib
import json
import struct
from dataclasses import dataclass
from typing import Any

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from lifeboard.core.auth import b64url

ES256, EDDSA = -7, -8
SOFT_AAGUID = bytes(15) + b"\x01"
# authenticatorData flags
UP, UV, BE, BS, AT = 0x01, 0x04, 0x08, 0x10, 0x40

PrivateKey = ec.EllipticCurvePrivateKey | ed25519.Ed25519PrivateKey


@dataclass
class SoftAuthenticator:
    """Keys derive from cred_id, so two instances with one cred_id are the same passkey."""

    cred_id: str = "cred-1"
    alg: int = ES256
    backed_up: bool = True
    id_length: int = 16

    @property
    def raw_id(self) -> bytes:
        digest = hashlib.sha256(f"soft-id:{self.cred_id}".encode()).digest()
        return (digest * (self.id_length // len(digest) + 1))[: self.id_length]

    @property
    def id(self) -> str:
        return b64url(self.raw_id)

    def _key(self, alg: int) -> PrivateKey:
        seed = hashlib.sha256(f"soft-key:{self.cred_id}:{alg}".encode()).digest()
        if alg == EDDSA:
            return ed25519.Ed25519PrivateKey.from_private_bytes(seed)
        return ec.derive_private_key(int.from_bytes(seed[:31]) + 1, ec.SECP256R1())  # < n

    def _cose_key(self, alg: int) -> bytes:
        public = self._key(alg).public_key()
        if isinstance(public, ed25519.Ed25519PublicKey):
            raw = public.public_bytes(Encoding.Raw, PublicFormat.Raw)
            return cbor2.dumps({1: 1, 3: EDDSA, -1: 6, -2: raw})
        numbers = public.public_numbers()
        x, y = numbers.x.to_bytes(32, "big"), numbers.y.to_bytes(32, "big")
        return cbor2.dumps({1: 2, 3: ES256, -1: 1, -2: x, -3: y})

    def _sign(self, message: bytes) -> bytes:
        key = self._key(self.alg)
        if isinstance(key, ed25519.Ed25519PrivateKey):
            return key.sign(message)
        return key.sign(message, ec.ECDSA(hashes.SHA256()))

    def _auth_data(
        self, rp_id: str, user_present: bool, user_verified: bool, sign_count: int, flags: int = 0
    ) -> bytes:
        flags |= (UP if user_present else 0) | (UV if user_verified else 0)
        if self.backed_up:
            flags |= BE | BS
        return (
            hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", sign_count)
        )

    @staticmethod
    def _client_data(kind: str, challenge: str, origin: str, cross_origin: bool = False) -> bytes:
        data = {"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": cross_origin}
        return json.dumps(data).encode()

    def register(
        self,
        *,
        challenge: str,
        origin: str,
        rp_id: str,
        user_verified: bool = True,
        transports: tuple[str, ...] = ("internal", "hybrid"),
        user_present: bool = True,
        client_data_type: str = "webauthn.create",
        alg: int | None = None,
        raw_id: str | None = None,
        fmt: str = "none",
        att_stmt: dict[str, Any] | None = None,
        cose_key: bytes | None = None,
        cross_origin: bool = False,
        sign_count: int = 0,
        self_attest: bool = False,
    ) -> dict[str, Any]:
        """fmt, att_stmt and cose_key (real verifier only) override the attestation;
        self_attest makes a "packed" self-attestation signed with the credential key."""
        if cose_key is None:
            cose_key = self._cose_key(self.alg if alg is None else alg)
        attested = SOFT_AAGUID + struct.pack(">H", len(self.raw_id)) + self.raw_id + cose_key
        auth_data = self._auth_data(rp_id, user_present, user_verified, sign_count, AT) + attested
        client_data = self._client_data(client_data_type, challenge, origin, cross_origin)
        if self_attest:
            message = auth_data + hashlib.sha256(client_data).digest()
            fmt, att_stmt = "packed", {"alg": ES256, "sig": self._sign(message)}
        attestation = cbor2.dumps({"fmt": fmt, "attStmt": att_stmt or {}, "authData": auth_data})
        return {
            "id": self.id,
            "rawId": raw_id or self.id,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url(client_data),
                "attestationObject": b64url(attestation),
                "transports": list(transports),
            },
            "clientExtensionResults": {},
        }

    def authenticate(
        self,
        *,
        challenge: str,
        origin: str,
        rp_id: str,
        user_handle: bytes | None,
        sign_count: int,
        user_verified: bool = True,
        user_present: bool = True,
        client_data_type: str = "webauthn.get",
        raw_id: str | None = None,
        bad_signature: bool = False,
        cross_origin: bool = False,
    ) -> dict[str, Any]:
        auth_data = self._auth_data(rp_id, user_present, user_verified, sign_count)
        client_data = self._client_data(client_data_type, challenge, origin, cross_origin)
        message = auth_data + hashlib.sha256(client_data).digest()
        signature = self._sign(message)
        if bad_signature:
            signature = signature[:-1] + bytes([signature[-1] ^ 1])
        response: dict[str, Any] = {
            "clientDataJSON": b64url(client_data),
            "authenticatorData": b64url(auth_data),
            "signature": b64url(signature),
        }
        if user_handle is not None:
            response["userHandle"] = b64url(user_handle)
        return {
            "id": self.id,
            "rawId": raw_id or self.id,
            "type": "public-key",
            "response": response,
            "clientExtensionResults": {},
        }
