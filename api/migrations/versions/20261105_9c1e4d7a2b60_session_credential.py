"""tie sessions to the passkey that created them

Revision ID: 9c1e4d7a2b60
Revises: f33490c21f62
Create Date: 2026-11-05 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c1e4d7a2b60"
down_revision: str | Sequence[str] | None = "f33490c21f62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Existing sessions stay NULL (not tied to a passkey); a passkey reset deletes them all.
    with op.batch_alter_table("core_session") as batch_op:
        batch_op.add_column(
            sa.Column("credential_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("core_session") as batch_op:
        batch_op.drop_column("credential_id")
