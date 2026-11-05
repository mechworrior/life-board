"""add core_setup_token.reset_passkeys where an earlier f33490c21f62 left it out

Revision ID: 17d9e7cda4f4
Revises: 9c1e4d7a2b60
Create Date: 2026-11-05 22:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "17d9e7cda4f4"
down_revision: str | Sequence[str] | None = "9c1e4d7a2b60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # add7d43 added reset_passkeys to f33490c21f62 in place, so a database stamped f33490c21f62
    # before that commit lacks it, even once upgraded to 9c1e4d7a2b60. Add it only if missing.
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("core_setup_token")}
    if "reset_passkeys" not in columns:
        with op.batch_alter_table("core_setup_token") as batch_op:
            batch_op.add_column(
                sa.Column("reset_passkeys", sa.Boolean(), nullable=False, server_default=sa.false())
            )


def downgrade() -> None:
    """Downgrade schema."""
    # Nothing to undo: f33490c21f62 owns the column, and drops it on its own downgrade.
