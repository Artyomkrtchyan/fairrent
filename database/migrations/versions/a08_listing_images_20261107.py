"""Store listing image URLs in a nullable JSON array column.

Revision ID: a08_listing_images_20261107
Revises: a07_neighborhood_price_index
Create Date: 2026-11-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a08_listing_images_20261107"
down_revision: Union[str, Sequence[str], None] = "a07_neighborhood_price_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("listings", sa.Column("images", sa.JSON(), nullable=True))
    # Preserve image data already captured in raw_data for existing listings.
    op.execute("""
        UPDATE listings
        SET images = raw_data -> 'images'
        WHERE json_typeof(raw_data -> 'images') = 'array'
    """)
    op.create_check_constraint(
        "ck_listings_images_array_or_null",
        "listings",
        "images IS NULL OR json_typeof(images) = 'array'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_listings_images_array_or_null", "listings", type_="check")
    op.drop_column("listings", "images")
