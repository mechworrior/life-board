"""initial

Revision ID: 25fe0203a888
Revises:
Create Date: 2026-11-03 12:34:20.792120

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "25fe0203a888"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
