"""library

Revision ID: 1bf00b6d6409
Revises: 17d9e7cda4f4
Create Date: 2026-11-03 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1bf00b6d6409"
down_revision: str | Sequence[str] | None = "17d9e7cda4f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "library_items",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("subtitle", sa.String(), nullable=True),
        sa.Column("title_yomi", sa.String(), nullable=True),
        sa.Column("series", sa.String(), nullable=True),
        sa.Column("series_index", sa.String(), nullable=True),
        sa.Column("edition", sa.String(), nullable=True),
        sa.Column("creators", sa.JSON(), nullable=False),
        sa.Column("isbn13", sa.String(), nullable=True),
        sa.Column("attrs", sa.JSON(), nullable=False),
        sa.Column("location", sa.String(), nullable=True),
        sa.Column("lent_to", sa.String(), nullable=True),
        sa.Column("notes", sa.String(), nullable=True),
        sa.Column("acquired_at", sa.Date(), nullable=True),
        sa.Column("collection_ids", sa.JSON(), nullable=False),
        sa.Column("lent_at", sa.DateTime(), nullable=True),
        sa.Column("metadata", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("metadata_source", sa.String(), nullable=True),
        sa.Column("metadata_fetched_at", sa.DateTime(), nullable=True),
        sa.Column("metadata_pending", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_library_items_isbn13"), "library_items", ["isbn13"], unique=False)
    op.create_table(
        "library_collections",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "library_item_collections",
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("collection_id", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("item_id", "collection_id"),
    )
    op.create_table(
        "library_lookup_cache",
        sa.Column("isbn13", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("raw", sa.Text(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("isbn13"),
    )
    op.execute(
        "CREATE VIRTUAL TABLE library_items_fts USING fts5("
        "item_id UNINDEXED, title, yomi, series, creators, notes, tokenize='trigram')"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TABLE IF EXISTS library_items_fts")
    op.drop_table("library_lookup_cache")
    op.drop_table("library_item_collections")
    op.drop_table("library_collections")
    op.drop_index(op.f("ix_library_items_isbn13"), table_name="library_items")
    op.drop_table("library_items")
