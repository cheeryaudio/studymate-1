"""hot-query indexes: papers.status + agent_tasks(task_type/status/related_paper_id)

给全站最热的过滤列补索引：
- papers.status —— scheduler 每 60s + RAG 库查询 + 各类计数都按它过滤
- agent_tasks.task_type / status —— stale/orphan 检测每 tick 扫全表
- agent_tasks.related_paper_id —— orphan 检测的相关子查询按它关联
表数据量增长后没索引会退化成全表扫描。

Revision ID: b9e1d3f5a7c2
Revises: a8d0f2c4e6b9
Create Date: 2026-07-01 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'b9e1d3f5a7c2'
down_revision: Union[str, None] = 'a8d0f2c4e6b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (index_name, table, column) —— 名字对齐 SQLAlchemy index=True 的 ix_<table>_<col> 约定，
# 这样后续 autogenerate 不会误判成需要重建。
_INDEXES = [
    ("ix_papers_status", "papers", "status"),
    ("ix_agent_tasks_task_type", "agent_tasks", "task_type"),
    ("ix_agent_tasks_status", "agent_tasks", "status"),
    ("ix_agent_tasks_related_paper_id", "agent_tasks", "related_paper_id"),
]


def upgrade() -> None:
    bind = op.get_bind()
    existing: dict[str, set[str]] = {}

    def _has(table: str, name: str) -> bool:
        if table not in existing:
            try:
                from sqlalchemy import inspect

                insp = inspect(bind)
                existing[table] = {ix["name"] for ix in insp.get_indexes(table)}
            except Exception:
                existing[table] = set()
        return name in existing[table]

    for name, table, column in _INDEXES:
        if not _has(table, name):
            op.create_index(name, table, [column])


def downgrade() -> None:
    for name, table, _column in _INDEXES:
        op.drop_index(name, table_name=table)
