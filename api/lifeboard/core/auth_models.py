"""Core-owned auth tables. Datetimes are aware UTC (SQLModel's UTCDateTime enforces it)."""

from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import String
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
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime | None = None


class CoreSession(SQLModel, table=True):
    __tablename__ = "core_session"

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(unique=True)  # sha256 hex of the raw token
    created_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime  # absolute


class CoreAuthChallenge(SQLModel, table=True):
    __tablename__ = "core_auth_challenge"

    id: int | None = Field(default=None, primary_key=True)
    flow_id: str = Field(unique=True)
    kind: Literal["register", "login"] = Field(sa_type=String)
    challenge: bytes
    expires_at: datetime


class CoreSetupToken(SQLModel, table=True):
    __tablename__ = "core_setup_token"

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(unique=True)
    expires_at: datetime
    used_at: datetime | None = None
