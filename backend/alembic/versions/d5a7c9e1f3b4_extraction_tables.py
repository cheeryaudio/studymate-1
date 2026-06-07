"""structured extraction tables (extraction_tables + extraction_cells)

Revision ID: d5a7c9e1f3b4
Revises: c3f5a7b9d1e2
Create Date: 2026-06-06 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = 'd5a7c9e1f3b4'
down_revision: Union[str, None] = 'c3f5a7b9d1e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 跨方言 JSON：Postgres 用 JSONB，其它（SQLite）退回 JSON。
JSONCol = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        'extraction_tables',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=200), server_default='未命名抽取表', nullable=False),
        sa.Column('paper_ids', JSONCol, nullable=False),
        sa.Column('columns', JSONCol, nullable=False),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'extraction_cells',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('table_id', sa.String(length=36), nullable=False),
        sa.Column('paper_id', sa.String(length=36), nullable=False),
        sa.Column('column_key', sa.String(length=64), nullable=False),
        sa.Column('value', sa.Text(), nullable=True),
        sa.Column('evidence', JSONCol, nullable=True),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['table_id'], ['extraction_tables.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['paper_id'], ['papers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('table_id', 'paper_id', 'column_key', name='uq_extraction_cell'),
    )
    op.create_index('ix_extraction_cells_table_id', 'extraction_cells', ['table_id'])


def downgrade() -> None:
    op.drop_index('ix_extraction_cells_table_id', table_name='extraction_cells')
    op.drop_table('extraction_cells')
    op.drop_table('extraction_tables')
