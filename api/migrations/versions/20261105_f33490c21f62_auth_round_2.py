"""auth round 2: stateless flows, single owner row, passkey-reset tokens

Revision ID: f33490c21f62
Revises: 70171a5ce8cc
Create Date: 2026-11-05 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f33490c21f62"
down_revision: str | Sequence[str] | None = "70171a5ce8cc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Pending challenges are now signed flow ids; any stored ones are simply dropped.
    op.drop_table("core_auth_challenge")
    op.create_table(
        "core_used_flow",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("flow_hash", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("expires_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("flow_hash"),
    )
    # SQLite cannot add a constraint in place: batch mode copies the table.
    with op.batch_alter_table("core_owner", recreate="always") as batch_op:
        batch_op.create_check_constraint("ck_core_owner_single_row", "id = 1")
    with op.batch_alter_table("core_setup_token") as batch_op:
        batch_op.add_column(
            sa.Column("reset_passkeys", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("core_setup_token") as batch_op:
        batch_op.drop_column("reset_passkeys")
    with op.batch_alter_table("core_owner", recreate="always") as batch_op:
        batch_op.drop_constraint("ck_core_owner_single_row", type_="check")
    op.drop_table("core_used_flow")
    op.create_table(
        "core_auth_challenge",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("flow_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("challenge", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("flow_id"),
    )
