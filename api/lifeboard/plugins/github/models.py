"""GitHub tables and API schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import JSON, Column, String
from sqlmodel import Field, SQLModel

Kind = Literal["pr", "review", "issue"]
# unknown: the token may not read it, or there were too many PRs to ask for each.
Ci = Literal["passing", "failing", "pending", "none", "unknown"]
ErrorKind = Literal["token_rejected", "forbidden", "rate_limited", "unreachable", "unexpected"]
# GitHub's verdict on the token. It holds until a refresh works, whatever else fails meanwhile.
TOKEN_ERRORS: tuple[ErrorKind, ...] = ("token_rejected", "forbidden")
Status = Literal["not_configured", "waiting", "ok", "error"]


# Personal repos only (Tony's decision): these, and those of the account the token belongs to.
OWNERS = ("mechworrior",)


def personal_owners(login: str) -> list[str]:
    return list({o.lower(): o for o in (*OWNERS, login)}.values())


class GithubItem(SQLModel, table=True):
    """An open pull request of Tony's (pr), one he should review, or an issue assigned to him."""

    __tablename__ = "github_items"

    kind: Kind = Field(sa_type=String, primary_key=True)
    repo: str = Field(primary_key=True)  # owner/name
    number: int = Field(primary_key=True)
    title: str
    author: str
    draft: bool = False
    ci: Ci | None = Field(default=None, sa_type=String)  # only for kind "pr"
    created_at: datetime
    updated_at: datetime


class GithubState(SQLModel, table=True):
    """Single row (id 1): how the last refresh went. The items are from `refreshed_at`, or
    older where that refresh could not see everything."""

    __tablename__ = "github_state"

    id: int = Field(default=1, primary_key=True)
    login: str | None = None  # whose token it is
    refreshed_at: datetime | None = None  # the last refresh that worked
    incomplete: bool = False  # that refresh could not list everything
    # Owners whose repos the token may not search. Their stored items may be out of date.
    unreadable_owners: list[str] = Field(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    error: ErrorKind | None = Field(
        default=None, sa_type=String
    )  # why the last one failed (TOKEN_ERRORS)
    retry_at: datetime | None = None  # ask nothing before this (rate limit)
    limited: int = 0  # rate limits in a row


class GithubItemOut(BaseModel):
    repo: str
    number: int
    title: str
    url: str
    author: str
    draft: bool
    ci: Ci | None
    created_at: datetime
    updated_at: datetime


class GithubOverview(BaseModel):
    status: Status
    error: ErrorKind | None = None
    login: str | None = None
    refreshed_at: datetime | None = None
    incomplete: bool = False
    unreadable_owners: list[str] = []
    pull_requests: list[GithubItemOut] = []
    review_requests: list[GithubItemOut] = []
    assigned_issues: list[GithubItemOut] = []


def item_url(item: GithubItem) -> str:
    """Built here from checked parts, so it can only point at github.com."""
    path = "issues" if item.kind == "issue" else "pull"
    return f"https://github.com/{item.repo}/{path}/{item.number}"
