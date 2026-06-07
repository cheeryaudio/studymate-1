"""widen agent_tasks.status to fit 'retrying'

基线把 status 建成 VARCHAR(7)（当时最长取值 'running'）。新增的 'retrying'(8) 会触发
StringDataRightTruncationError。这里把列放宽到 VARCHAR(20) 以容纳现有及未来取值。

Revision ID: b2d4f6a8c0e1
Revises: a1c2e3b4d5f6
Create Date: 2026-06-03 00:10:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b2d4f6a8c0e1'
down_revision: Union[str, None] = 'a1c2e3b4d5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        'agent_tasks', 'status',
        existing_type=sa.String(length=7),
        type_=sa.String(length=20),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        'agent_tasks', 'status',
        existing_type=sa.String(length=20),
        type_=sa.String(length=7),
        existing_nullable=False,
    )
