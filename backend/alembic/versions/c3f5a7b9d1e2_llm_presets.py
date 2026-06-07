"""llm_presets table + users.active_llm_preset_id

Revision ID: c3f5a7b9d1e2
Revises: b2d4f6a8c0e1
Create Date: 2026-06-04 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3f5a7b9d1e2'
down_revision: Union[str, None] = 'b2d4f6a8c0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'llm_presets',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('provider', sa.String(length=40), nullable=False),
        sa.Column('model', sa.String(length=160), nullable=False),
        sa.Column('base_url', sa.String(length=500), nullable=True),
        sa.Column('api_key', sa.String(length=500), nullable=True),
        sa.Column('connection_mode', sa.String(length=20), server_default='official_api', nullable=False),
        sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    # 账户级「当前模型」指针；无 FK（删除预设时由应用层清理引用）。
    op.add_column('users', sa.Column('active_llm_preset_id', sa.String(length=36), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'active_llm_preset_id')
    op.drop_table('llm_presets')
