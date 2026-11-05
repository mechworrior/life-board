"""Admin commands: python -m lifeboard.cli issue-setup-token [--ttl-minutes 15] [--reset-passkeys].

A setup token authorises one passkey registration, and every registration needs one, even when
signed in: the first passkey, another device, or recovery. Registering signs out every session.
A plain token recovers a LOST passkey and keeps the others working; if a device or passkey may
be STOLEN, use --reset-passkeys, which also deletes every other passkey. Provisional design, kept
here so it is easy to swap.
"""

import argparse
import secrets
from datetime import timedelta

from sqlmodel import Session

from lifeboard.core.auth import hash_token
from lifeboard.core.auth_models import CoreSetupToken, utcnow
from lifeboard.core.db import get_engine, require_migrated
from lifeboard.core.settings import ConfigError, get_settings

MAX_TTL_MINUTES = 7 * 24 * 60


def issue_setup_token(db: Session, ttl: timedelta, *, reset_passkeys: bool = False) -> str:
    """Store the token's hash and return the raw token."""
    raw = secrets.token_urlsafe(32)
    db.add(
        CoreSetupToken(
            token_hash=hash_token(raw), expires_at=utcnow() + ttl, reset_passkeys=reset_passkeys
        )
    )
    db.commit()
    return raw


def _positive(value: str) -> int:
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    if n > MAX_TTL_MINUTES:
        raise argparse.ArgumentTypeError(f"must be at most {MAX_TTL_MINUTES} (7 days)")
    return n


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m lifeboard.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser(
        "issue-setup-token",
        help="print a one-time passkey setup token",
        description="A plain token adds a passkey or recovers a LOST one; the others keep "
        "working. If a device or passkey may be STOLEN, use --reset-passkeys.",
    )
    issue.add_argument("--ttl-minutes", type=_positive, default=15)
    issue.add_argument(
        "--reset-passkeys",
        action="store_true",
        help="registering with this token deletes every other passkey",
    )
    args = parser.parse_args(argv)

    if args.command == "issue-setup-token":
        try:
            require_migrated(get_settings())
        except ConfigError as e:
            parser.exit(1, f"{parser.prog}: {e}\n")
        with Session(get_engine()) as db:
            token = issue_setup_token(
                db, timedelta(minutes=args.ttl_minutes), reset_passkeys=args.reset_passkeys
            )
        print(token)


if __name__ == "__main__":
    main()
