"""Passkey registration and login, logout, and the current session."""

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, update
from sqlmodel import Session, col, select

from lifeboard.core.auth import (
    SESSION_COOKIE,
    b64url,
    clear_session_cookie,
    create_session,
    current_session,
    delete_session,
    hash_token,
    resolve_session,
    set_session_cookie,
)
from lifeboard.core.auth_models import (
    CoreAuthChallenge,
    CoreCredential,
    CoreSession,
    CoreSetupToken,
    utcnow,
)
from lifeboard.core.db import get_session
from lifeboard.core.settings import Settings, get_settings
from lifeboard.core.webauthn import (
    AuthenticationResponseJSON,
    AuthenticatorSelectionCriteria,
    CamelModel,
    PublicKeyCredentialCreationOptionsJSON,
    PublicKeyCredentialDescriptorJSON,
    PublicKeyCredentialParameters,
    PublicKeyCredentialRequestOptionsJSON,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialUserEntityJSON,
    RegistrationResponseJSON,
    WebAuthnError,
    WebAuthnUnavailable,
    WebAuthnVerifier,
    get_webauthn,
)

CHALLENGE_TTL = timedelta(minutes=5)
RP_NAME = "Life-Board"
USER_NAME = "owner"
ES256, RS256 = -7, -257

router = APIRouter(prefix="/api/auth", tags=["auth"])

Db = Annotated[Session, Depends(get_session)]
MaybeSession = Annotated[CoreSession | None, Depends(current_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
Verifier = Annotated[WebAuthnVerifier, Depends(get_webauthn)]


class Me(CamelModel):
    expires_at: datetime


class RegisterBeginRequest(CamelModel):
    setup_token: str | None = None


class RegisterBeginResponse(CamelModel):
    flow_id: str
    options: PublicKeyCredentialCreationOptionsJSON


class RegisterFinishRequest(CamelModel):
    flow_id: str
    setup_token: str | None = None
    credential: RegistrationResponseJSON


class LoginBeginResponse(CamelModel):
    flow_id: str
    options: PublicKeyCredentialRequestOptionsJSON


class LoginFinishRequest(CamelModel):
    flow_id: str
    credential: AuthenticationResponseJSON


def _failed() -> HTTPException:
    return HTTPException(status_code=401, detail="Authentication failed")


def _user_id(settings: Settings) -> bytes:
    # Fixed 32-byte handle for the single owner; stored nowhere.
    return hmac.new(settings.session_secret.encode(), b"webauthn-user-id", hashlib.sha256).digest()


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


def _new_challenge(db: Session, kind: Literal["register", "login"]) -> tuple[str, bytes]:
    now = utcnow()
    for stale in db.exec(select(CoreAuthChallenge).where(CoreAuthChallenge.expires_at <= now)):
        db.delete(stale)
    flow_id, challenge = secrets.token_urlsafe(16), secrets.token_bytes(32)
    db.add(
        CoreAuthChallenge(
            flow_id=flow_id, kind=kind, challenge=challenge, expires_at=now + CHALLENGE_TTL
        )
    )
    db.commit()
    return flow_id, challenge


def _consume_challenge(db: Session, flow_id: str, kind: str) -> bytes:
    """Single use: the row is deleted whether or not the flow then succeeds."""
    row = db.exec(select(CoreAuthChallenge).where(CoreAuthChallenge.flow_id == flow_id)).first()
    if row is None:
        raise _failed()
    row_kind, challenge, expires_at = row.kind, row.challenge, row.expires_at
    # Conditional delete so two concurrent finishes cannot both consume it.
    deleted = db.exec(delete(CoreAuthChallenge).where(CoreAuthChallenge.id == row.id))
    db.commit()
    if deleted.rowcount != 1 or row_kind != kind or expires_at <= utcnow():
        raise _failed()
    return challenge


def _start_session(db: Session, request: Request, response: Response) -> Me:
    # Rotate: the caller's old session (if any) dies with the new sign-in.
    delete_session(db, request.cookies.get(SESSION_COOKIE))
    value = create_session(db)
    set_session_cookie(response, value)
    row = resolve_session(db, value)
    assert row is not None
    return Me(expires_at=row.expires_at)


@router.post("/register/begin", response_model=RegisterBeginResponse)
def register_begin(
    body: RegisterBeginRequest, db: Db, settings: SettingsDep
) -> RegisterBeginResponse:
    # Always needs a setup token: a stolen session must not be able to add a passkey.
    if _valid_setup_token(db, body.setup_token) is None:
        raise HTTPException(status_code=403, detail="Not allowed")
    flow_id, challenge = _new_challenge(db, "register")
    options = PublicKeyCredentialCreationOptionsJSON(
        rp=PublicKeyCredentialRpEntity(id=settings.rp_id, name=RP_NAME),
        user=PublicKeyCredentialUserEntityJSON(
            id=b64url(_user_id(settings)), name=USER_NAME, display_name=USER_NAME
        ),
        challenge=b64url(challenge),
        pub_key_cred_params=[
            PublicKeyCredentialParameters(alg=ES256),
            PublicKeyCredentialParameters(alg=RS256),
        ],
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
    challenge = _consume_challenge(db, body.flow_id, "register")
    setup = _valid_setup_token(db, body.setup_token)
    if setup is None:
        raise HTTPException(status_code=403, detail="Not allowed")
    try:
        verified = verifier.verify_registration(
            body.credential,
            expected_challenge=challenge,
            expected_origin=settings.origin,
            expected_rp_id=settings.rp_id,
        )
    except WebAuthnUnavailable as e:
        raise HTTPException(status_code=503, detail="Passkeys are not available yet") from e
    except WebAuthnError as e:
        raise _failed() from e
    exists = select(CoreCredential).where(CoreCredential.credential_id == verified.credential_id)
    if db.exec(exists).first() is not None:
        raise HTTPException(status_code=409, detail="Passkey already registered")
    claimed = db.exec(
        update(CoreSetupToken)
        .where(CoreSetupToken.id == setup.id, col(CoreSetupToken.used_at).is_(None))
        .values(used_at=utcnow())
    )
    if claimed.rowcount != 1:
        raise HTTPException(status_code=403, detail="Not allowed")
    db.add(
        CoreCredential(
            credential_id=verified.credential_id,
            public_key=verified.public_key,
            sign_count=verified.sign_count,
            transports=json.dumps(verified.transports),
        )
    )
    db.commit()
    return _start_session(db, request, response)


@router.post("/login/begin", response_model=LoginBeginResponse)
def login_begin(db: Db, settings: SettingsDep) -> LoginBeginResponse:
    flow_id, challenge = _new_challenge(db, "login")
    options = PublicKeyCredentialRequestOptionsJSON(
        challenge=b64url(challenge),
        timeout=int(CHALLENGE_TTL.total_seconds() * 1000),
        rp_id=settings.rp_id,
        allow_credentials=_descriptors(db),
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
    challenge = _consume_challenge(db, body.flow_id, "login")
    credential = db.exec(
        select(CoreCredential).where(CoreCredential.credential_id == body.credential.id)
    ).first()
    if credential is None:
        raise _failed()
    try:
        sign_count = verifier.verify_authentication(
            body.credential,
            expected_challenge=challenge,
            expected_origin=settings.origin,
            expected_rp_id=settings.rp_id,
            public_key=credential.public_key,
            current_sign_count=credential.sign_count,
        )
    except WebAuthnUnavailable as e:
        raise HTTPException(status_code=503, detail="Passkeys are not available yet") from e
    except WebAuthnError as e:
        raise _failed() from e
    # A counter that fails to increase suggests a cloned authenticator; 0/0 means "no counter".
    if (sign_count or credential.sign_count) and sign_count <= credential.sign_count:
        raise _failed()
    credential.sign_count = sign_count
    credential.last_used_at = utcnow()
    db.add(credential)
    db.commit()
    return _start_session(db, request, response)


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
