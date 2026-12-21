"""library figures and goods: columns and a wider full-text index

Revision ID: a3c71d5e9b24
Revises: f108bad36f32
Create Date: 2026-12-21 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3c71d5e9b24"
down_revision: str | Sequence[str] | None = "f108bad36f32"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "item_id, title, yomi, series, creators, notes"


def _rebuild_fts(columns: str, copied: str) -> None:
    """Recreate library_items_fts with `columns`, copying the rows' `copied` columns. The text
    is copied, not recomputed: it is already normalized and holds the lookup fallback, which
    SQL cannot redo (and importing index_item would tie this migration to today's code)."""
    op.execute(f"CREATE TABLE library_items_fts_copy AS SELECT {copied} FROM library_items_fts")
    op.execute("DROP TABLE library_items_fts")
    op.execute(
        "CREATE VIRTUAL TABLE library_items_fts USING fts5("
        f"item_id UNINDEXED, {columns}, tokenize='trigram')"
    )
    op.execute(
        f"INSERT INTO library_items_fts ({copied}) SELECT {copied} FROM library_items_fts_copy"
    )
    op.execute("DROP TABLE library_items_fts_copy")


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("library_items", sa.Column("franchise", sa.String(), nullable=True))
    op.add_column("library_items", sa.Column("jan", sa.String(), nullable=True))
    op.add_column(
        "library_items",
        sa.Column("quantity", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column("library_items", sa.Column("price_paid", sa.Integer(), nullable=True))
    op.add_column("library_items", sa.Column("shop", sa.String(), nullable=True))
    op.add_column("library_items", sa.Column("release", sa.String(), nullable=True))
    op.create_index(op.f("ix_library_items_jan"), "library_items", ["jan"], unique=False)
    # Every existing row is a book: the two new columns stay empty.
    _rebuild_fts("title, yomi, series, creators, notes, franchise, characters", OLD)


def downgrade() -> None:
    """Downgrade schema."""
    _rebuild_fts("title, yomi, series, creators, notes", OLD)
    op.drop_index(op.f("ix_library_items_jan"), table_name="library_items")
    for name in ("release", "shop", "price_paid", "quantity", "jan", "franchise"):
        op.execute(f'ALTER TABLE library_items DROP COLUMN "{name}"')
