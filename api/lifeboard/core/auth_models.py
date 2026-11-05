"""Core-owned auth tables. Datetimes are aware UTC (SQLModel's UTCDateTime enforces it)."""

from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import CheckConstraint, String
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(UTC)


class CoreCredential(SQLModel, table=True):
    __tablename__ = "core_credential"

    id: int | None = Field(default=None, primary_key=True)
    credential_id: str = Field(unique=True)  # base64url
    public_key: bytes
    sign_count: int = 0
    transports: str = "[]"  # JSON list
    aaguid: str
    credential_device_type: Literal["single_device", "multi_device"] = Field(sa_type=String)
    credential_backed_up: bool
    user_verified: bool
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime | None = None


class CoreOwner(SQLModel, table=True):
    """Single row (id 1): the owner's random WebAuthn user handle."""

    __tablename__ = "core_owner"
    __table_args__ = (CheckConstraint("id = 1", name="ck_core_owner_single_row"),)

    id: int = Field(default=1, primary_key=True)
    user_handle: bytes


class CoreSession(SQLModel, table=True):
    __tablename__ = "core_session"

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(unique=True)  # sha256 hex of the raw token
    created_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime  # absolute
    # base64url id of the passkey that created it; NULL for sessions from before it was stored.
    credential_id: str | None = None


class CoreUsedFlow(SQLModel, table=True):
    """Signed flow ids that finished successfully, kept until they expire (single use)."""

    __tablename__ = "core_used_flow"

    id: int | None = Field(default=None, primary_key=True)
    flow_hash: str = Field(unique=True)  # sha256 hex of the flow id
    expires_at: datetime


class CoreSetupToken(SQLModel, table=True):
    __tablename__ = "core_setup_token"

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(unique=True)
    expires_at: datetime
    used_at: datetime | None = None
    # Registering with this token also deletes every other passkey (a device may be stolen).
    reset_passkeys: bool = False
