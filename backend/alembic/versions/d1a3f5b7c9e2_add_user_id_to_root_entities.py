"""给根实体加 user_id（多租户地基）+ 回填到现有唯一用户

22 张业务表此前没有任何归属列。这一版给 10 张**根实体**表加上
`user_id -> users.id (ON DELETE CASCADE)`，并把存量数据全部回填给库里
第一个（按 created_at）用户。子表通过外键级联归属，不重复加列。

可安全回滚：downgrade 只删列，不动数据。

Revision ID: d1a3f5b7c9e2
Revises: c0d2e4f6a8b1
Create Date: 2026-07-31 10:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1a3f5b7c9e2"
down_revision: str | None = "c0d2e4f6a8b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: 根实体表。子表（messages / document_sections / extraction_cells / …）
#: 靠 FK 级联归属，不加列。
OWNED_TABLES: tuple[str, ...] = (
    "papers",
    "conversations",
    "topics",
    "workspaces",
    "agent_memories",
    "analysis_runs",
    "llm_presets",
    "agent_tasks",
    "graph_entities",
    "extraction_tables",
)


def _existing_tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    present = _existing_tables(bind)

    for table in OWNED_TABLES:
        if table not in present:
            # 某些表是后来才加的；老库跑到这一版时可能还没有，跳过即可
            continue
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("user_id", sa.String(length=36), nullable=True))
            batch.create_index(f"ix_{table}_user_id", ["user_id"])
            batch.create_foreign_key(
                f"fk_{table}_user_id_users",
                "users",
                ["user_id"],
                ["id"],
                ondelete="CASCADE",
            )

    # 回填：库里只有一个用户（单人使用），把所有存量数据判给它。
    # 多于一个用户时不猜——留 NULL，compat 模式下所有人仍然都看得到，
    # 由人工决定怎么分。
    owner = bind.execute(
        sa.text("SELECT id FROM users ORDER BY created_at ASC LIMIT 2")
    ).fetchall()
    if len(owner) == 1:
        owner_id = owner[0][0]
        for table in OWNED_TABLES:
            if table not in present:
                continue
            bind.execute(
                sa.text(f"UPDATE {table} SET user_id = :uid WHERE user_id IS NULL"),
                {"uid": owner_id},
            )


def downgrade() -> None:
    bind = op.get_bind()
    present = _existing_tables(bind)
    for table in reversed(OWNED_TABLES):
        if table not in present:
            continue
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_user_id_users", type_="foreignkey")
            batch.drop_index(f"ix_{table}_user_id")
            batch.drop_column("user_id")
