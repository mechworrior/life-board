"""Admin commands: python -m lifeboard.cli issue-setup-token [--ttl-minutes 15].

A setup token authorises one passkey registration, and every registration needs one, even when
signed in: the first passkey, another device, or recovery after losing all of them. Provisional
design, kept here so it is easy to swap.
"""

import argparse
import secrets
from datetime import timedelta

from sqlmodel import Session

from lifeboard.core.auth import hash_token
from lifeboard.core.auth_models import CoreSetupToken, utcnow
from lifeboard.core.db import get_engine


def issue_setup_token(db: Session, ttl: timedelta) -> str:
    """Store the token's hash and return the raw token."""
    raw = secrets.token_urlsafe(32)
    db.add(CoreSetupToken(token_hash=hash_token(raw), expires_at=utcnow() + ttl))
    db.commit()
    return raw


def _positive(value: str) -> int:
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return n


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m lifeboard.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser("issue-setup-token", help="print a one-time passkey setup token")
    issue.add_argument("--ttl-minutes", type=_positive, default=15)
    args = parser.parse_args(argv)

    if args.command == "issue-setup-token":
        with Session(get_engine()) as db:
            token = issue_setup_token(db, timedelta(minutes=args.ttl_minutes))
        print(token)


if __name__ == "__main__":
    main()
