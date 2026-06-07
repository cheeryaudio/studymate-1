"""task retry fields (retry_count, next_retry_at)

Revision ID: a1c2e3b4d5f6
Revises: 651edb9c4671
Create Date: 2026-06-03 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1c2e3b4d5f6'
down_revision: Union[str, None] = '651edb9c4671'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 重试可观测性字段。status 列为 VARCHAR(native_enum=False)，新增的 'retrying'
    # 取值无需改 schema。retry_count 给已有行回填 0。
    op.add_column(
        'agent_tasks',
        sa.Column('retry_count', sa.Integer(), server_default='0', nullable=False),
    )
    op.add_column(
        'agent_tasks',
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('agent_tasks', 'next_retry_at')
    op.drop_column('agent_tasks', 'retry_count')
