"""Passkey registration and login, logout, and the current session."""

import base64
import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from lifeboard.core.auth import (
    SESSION_COOKIE,
    b64url,
    clear_session_cookie,
    current_session,
    delete_session,
    hash_token,
    rotate_session,
    set_session_cookie,
)
from lifeboard.core.auth_models import (
    CoreCredential,
    CoreOwner,
    CoreSession,
    CoreSetupToken,
    CoreUsedFlow,
    utcnow,
)
from lifeboard.core.db import get_session
from lifeboard.core.settings import Settings, get_settings
from lifeboard.core.webauthn import (
    MAX_CREDENTIAL_ID_BYTES,
    SUPPORTED_PUB_KEY_ALGS,
    AuthenticationResponseJSON,
    AuthenticatorSelectionCriteria,
    Base64Url,
    CamelModel,
    PublicKeyCredentialCreationOptionsJSON,
    PublicKeyCredentialDescriptorJSON,
    PublicKeyCredentialParameters,
    PublicKeyCredentialRequestOptionsJSON,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialUserEntityJSON,
    RegistrationResponseJSON,
    RequestModel,
    WebAuthnError,
    WebAuthnVerifier,
    get_webauthn,
)

CHALLENGE_TTL = timedelta(minutes=5)
FLOW_KEY_LABEL = b"lifeboard-flow-v1"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
RP_NAME = "Life-Board"
USER_NAME = "owner"
# Unpadded base64url length of the longest credential id.
MAX_CREDENTIAL_ID_CHARS = -(-MAX_CREDENTIAL_ID_BYTES * 4 // 3)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# payload.mac, both base64url. Only the charset is checked here; _open_flow checks the rest.
FlowId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]*(\.[A-Za-z0-9_-]*)?$")]

Db = Annotated[Session, Depends(get_session)]
MaybeSession = Annotated[CoreSession | None, Depends(current_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
Verifier = Annotated[WebAuthnVerifier, Depends(get_webauthn)]


class Me(CamelModel):
    expires_at: datetime


class RegisterBeginRequest(RequestModel):
    setup_token: Base64Url | None = None


class RegisterBeginResponse(CamelModel):
    flow_id: str
    options: PublicKeyCredentialCreationOptionsJSON


class RegisterFinishRequest(RequestModel):
    flow_id: FlowId
    setup_token: Base64Url | None = None
    credential: RegistrationResponseJSON


class LoginBeginResponse(CamelModel):
    flow_id: str
    options: PublicKeyCredentialRequestOptionsJSON


class LoginFinishRequest(RequestModel):
    flow_id: FlowId
    credential: AuthenticationResponseJSON


def _failed() -> HTTPException:
    return HTTPException(status_code=401, detail="Authentication failed")


def owner_user_handle(db: Session) -> bytes:
    """The owner's random 32-byte WebAuthn user handle, created on first use."""
    row = db.get(CoreOwner, 1)
    if row is None:
        db.add(CoreOwner(id=1, user_handle=secrets.token_bytes(32)))
        try:
            db.commit()
        except IntegrityError:  # a concurrent request created it first
            db.rollback()
        row = db.get(CoreOwner, 1)
        assert row is not None
    return row.user_handle


def _valid_setup_token(db: Session, raw: str | None) -> CoreSetupToken | None:
    if not raw:
        return None
    row = db.exec(
        select(CoreSetupToken).where(CoreSetupToken.token_hash == hash_token(raw))
    ).first()
    if row is None or row.used_at is not None or row.expires_at <= utcnow():
        return None
    return row


def _descriptors(db: Session) -> list[PublicKeyCredentialDescriptorJSON]:
    return [
        PublicKeyCredentialDescriptorJSON(id=c.credential_id, transports=json.loads(c.transports))
        for c in db.exec(select(CoreCredential).order_by(CoreCredential.id)).all()
    ]


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _flow_mac(settings: Settings, payload: str) -> str:
    # Domain-separated, so the flow key never equals the session-signing key.
    key = hmac.new(settings.session_secret.encode(), FLOW_KEY_LABEL, hashlib.sha256).digest()
    return b64url(hmac.new(key, payload.encode(), hashlib.sha256).digest())


def _new_flow(settings: Settings, kind: Literal["register", "login"]) -> tuple[str, bytes]:
    """A signed, self-contained flow id. Begin writes nothing, so anonymous floods cost nothing."""
    challenge = secrets.token_bytes(32)
    exp = (utcnow() + CHALLENGE_TTL - _EPOCH) // timedelta(microseconds=1)
    data = {"kind": kind, "challenge": b64url(challenge), "exp": exp}
    payload = b64url(json.dumps(data, separators=(",", ":")).encode())
    return f"{payload}.{_flow_mac(settings, payload)}", challenge


def _open_flow(settings: Settings, flow_id: str, kind: str) -> tuple[bytes, datetime]:
    """Check the signature, kind and expiry; return the challenge and expiry."""
    payload, _, mac = flow_id.rpartition(".")
    try:
        expected = _flow_mac(settings, payload).encode()
        if not payload or not hmac.compare_digest(mac.encode(), expected):
            raise _failed()
        data = json.loads(_b64url_decode(payload))
        challenge = _b64url_decode(data["challenge"])
        expires_at = _EPOCH + timedelta(microseconds=data["exp"])
        flow_kind = data["kind"]
    except (ValueError, KeyError, TypeError) as e:
        raise _failed() from e
    if flow_kind != kind or expires_at <= utcnow():
        raise _failed()
    return challenge, expires_at


def _claim_flow(db: Session, flow_id: str, expires_at: datetime) -> None:
    """Record a verified finish. The unique hash makes any second finish, even a concurrent
    one, fail. Finishes refused before this write nothing; one refused after it (a lost
    sign-count or setup-token race, a deleted credential) keeps its row, which is harmless."""
    db.exec(delete(CoreUsedFlow).where(col(CoreUsedFlow.expires_at) <= utcnow()))
    db.add(CoreUsedFlow(flow_hash=hash_token(flow_id), expires_at=expires_at))
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise _failed() from e


def _start_session(db: Session, request: Request, response: Response, credential_id: str) -> Me:
    # Rotate: the caller's old session (if any) dies with the new sign-in. Commits the open
    # transaction, so the caller's changes land together with the session.
    value, expires_at = rotate_session(db, request.cookies.get(SESSION_COOKIE), credential_id)
    set_session_cookie(response, value)
    return Me(expires_at=expires_at)


@router.post(
    "/register/begin", response_model=RegisterBeginResponse, response_model_exclude_none=True
)
def register_begin(
    body: RegisterBeginRequest, db: Db, settings: SettingsDep
) -> RegisterBeginResponse:
    # Always needs a setup token: a stolen session must not be able to add a passkey.
    if _valid_setup_token(db, body.setup_token) is None:
        raise HTTPException(status_code=403, detail="Not allowed")
    flow_id, challenge = _new_flow(settings, "register")
    options = PublicKeyCredentialCreationOptionsJSON(
        rp=PublicKeyCredentialRpEntity(id=settings.rp_id, name=RP_NAME),
        user=PublicKeyCredentialUserEntityJSON(
            id=b64url(owner_user_handle(db)), name=USER_NAME, display_name=USER_NAME
        ),
        challenge=b64url(challenge),
        pub_key_cred_params=[PublicKeyCredentialParameters(alg=a) for a in SUPPORTED_PUB_KEY_ALGS],
        timeout=int(CHALLENGE_TTL.total_seconds() * 1000),
        exclude_credentials=_descriptors(db),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key="required", require_resident_key=True, user_verification="required"
        ),
    )
    return RegisterBeginResponse(flow_id=flow_id, options=options)


@router.post("/register/finish", response_model=Me)
def register_finish(
    body: RegisterFinishRequest,
    request: Request,
    response: Response,
    db: Db,
    settings: SettingsDep,
    verifier: Verifier,
) -> Me:
    challenge, flow_expires_at = _open_flow(settings, body.flow_id, "register")
    setup = _valid_setup_token(db, body.setup_token)
    if setup is None:
        raise HTTPException(status_code=403, detail="Not allowed")
    try:
        verified = verifier.verify_registration(
            body.credential,
            expected_challenge=challenge,
            expected_origin=settings.origin,
            expected_rp_id=settings.rp_id,
            require_user_verification=True,
            supported_pub_key_algs=SUPPORTED_PUB_KEY_ALGS,
        )
    except WebAuthnError as e:
        raise _failed() from e
    _claim_flow(db, body.flow_id, flow_expires_at)
    claimed = db.exec(
        update(CoreSetupToken)
        .where(CoreSetupToken.id == setup.id, col(CoreSetupToken.used_at).is_(None))
        .values(used_at=utcnow())
    )
    if claimed.rowcount != 1:
        raise HTTPException(status_code=403, detail="Not allowed")
    credential = CoreCredential(
        credential_id=verified.credential_id,
        public_key=verified.public_key,
        sign_count=verified.sign_count,
        transports=json.dumps(verified.transports),
        aaguid=verified.aaguid,
        credential_device_type=verified.credential_device_type,
        credential_backed_up=verified.credential_backed_up,
        user_verified=verified.user_verified,
    )
    db.add(credential)
    try:
        db.flush()
    except IntegrityError as e:  # the credential exists; the token claim rolls back too
        db.rollback()
        raise HTTPException(status_code=409, detail="Passkey already registered") from e
    if setup.reset_passkeys:  # a device may be stolen: only the new passkey survives
        db.exec(delete(CoreCredential).where(col(CoreCredential.id) != credential.id))
    # A setup token is also the recovery path: sign out every existing session, in the same
    # transaction as any passkey reset.
    db.exec(delete(CoreSession))
    return _start_session(db, request, response, verified.credential_id)


@router.post("/login/begin", response_model=LoginBeginResponse, response_model_exclude_none=True)
def login_begin(settings: SettingsDep) -> LoginBeginResponse:
    flow_id, challenge = _new_flow(settings, "login")
    options = PublicKeyCredentialRequestOptionsJSON(
        challenge=b64url(challenge),
        timeout=int(CHALLENGE_TTL.total_seconds() * 1000),
        rp_id=settings.rp_id,
        # Resident keys are required, so discoverable login needs no list, and anonymous
        # callers learn no credential ids or transports.
        allow_credentials=[],
        user_verification="required",
    )
    return LoginBeginResponse(flow_id=flow_id, options=options)


@router.post("/login/finish", response_model=Me)
def login_finish(
    body: LoginFinishRequest,
    request: Request,
    response: Response,
    db: Db,
    settings: SettingsDep,
    verifier: Verifier,
) -> Me:
    challenge, flow_expires_at = _open_flow(settings, body.flow_id, "login")
    if len(body.credential.id) > MAX_CREDENTIAL_ID_CHARS:  # never registered; skip the lookup
        raise _failed()
    credential = db.exec(
        select(CoreCredential).where(CoreCredential.credential_id == body.credential.id)
    ).first()
    if credential is None:
        raise _failed()
    try:
        verified = verifier.verify_authentication(
            body.credential,
            expected_challenge=challenge,
            expected_origin=settings.origin,
            expected_rp_id=settings.rp_id,
            require_user_verification=True,
            expected_user_handle=owner_user_handle(db),
            public_key=credential.public_key,
            current_sign_count=credential.sign_count,
        )
    except WebAuthnError as e:
        raise _failed() from e
    # A counter that fails to increase suggests a cloned authenticator; 0/0 means "no counter".
    # A fast path that refuses before the flow is claimed; the UPDATE below re-checks it.
    sign_count = verified.new_sign_count
    if (sign_count or credential.sign_count) and sign_count <= credential.sign_count:
        raise _failed()
    pk, credential_id = credential.id, credential.credential_id
    _claim_flow(db, body.flow_id, flow_expires_at)
    # Conditional and in one transaction with the new session: if a passkey reset deleted this
    # credential, or a concurrent login stored a higher count, since it was read, no session is
    # created.
    updated = db.exec(
        update(CoreCredential)
        .where(
            col(CoreCredential.id) == pk,
            # 0/0 only for an authenticator that has never counted.
            col(CoreCredential.sign_count) < sign_count
            if sign_count
            else col(CoreCredential.sign_count) == 0,
        )
        .values(
            sign_count=sign_count,
            credential_backed_up=verified.credential_backed_up,
            credential_device_type=verified.credential_device_type,
            user_verified=verified.user_verified,
            last_used_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise _failed()
    return _start_session(db, request, response, credential_id)


@router.post("/logout", status_code=204)
def logout(request: Request, db: Db) -> Response:
    delete_session(db, request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=204)
    clear_session_cookie(response)
    return response


@router.get("/me", response_model=Me)
def me(session: MaybeSession) -> Me:
    if session is None:  # AuthMiddleware already rejects this
        raise HTTPException(status_code=401, detail="Not authenticated")
    return Me(expires_at=session.expires_at)
