"""persist exact Qdrant collection used by each paper

Revision ID: c0d2e4f6a8b1
Revises: b9e1d3f5a7c2
Create Date: 2026-07-26 00:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c0d2e4f6a8b1"
down_revision: Union[str, None] = "b9e1d3f5a7c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "papers",
        sa.Column("embed_collection", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("papers", "embed_collection")
