"""users table

Revision ID: 651edb9c4671
Revises: 5671b4d11f39
Create Date: 2026-06-02 04:53:02.334553
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '651edb9c4671'
down_revision: Union[str, None] = '5671b4d11f39'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 仅新增 users 表；autogenerate 误报的 uq_* 约束（基线已建）已手工剔除。
    op.create_table(
        'users',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('username', sa.String(length=64), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_users_username'), 'users', ['username'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_users_username'), table_name='users')
    op.drop_table('users')
