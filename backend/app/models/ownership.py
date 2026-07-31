"""数据归属（多租户地基）。

现状：22 张业务表**没有一张带 user_id**。系统有 JWT 登录，但数据层是纯单租户——
任何登录用户看到的都是同一份数据。这在"只有 nik 一个人用"时无害，但：

- 论文方向（人机协同实证 HCI）需要多被试各自独立的库，否则实验设计根本跑不起来；
- 让导师/同学试用就等于把自己的库交出去；
- 这类改动的成本随数据量和代码量单调上升，**现在是最便宜的时候**。

设计取舍：只给**根实体**加 user_id（papers / conversations / topics / workspaces /
agent_memories / analysis_runs / llm_presets / agent_tasks / graph_entities /
extraction_tables）。子表（messages、document_sections、extraction_cells…）通过
外键级联归属于根实体，再加一列 user_id 只是冗余，反而多一处能写错的地方。

过滤在 app/scope.py 里用 SQLAlchemy 的 with_loader_criteria 全局织入，
所以业务代码里那 167 处查询**一处都不用改**。
"""

from __future__ import annotations

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column


class OwnedMixin:
    """给根实体加上「属于哪个用户」。

    刻意 nullable：
    - 存量数据迁移时先回填成唯一那个用户，但 worker 里创建的行（下载流水线在
      arq worker 跑，没有请求上下文）拿不到 user_id，会写成 NULL；
    - 因此默认的可见性规则是「自己的 + 无主的」，见 scope.py 的 compat 模式。
      真正要做多租户隔离时把 SCOPE_MODE 切成 strict，并让 worker 显式带上 owner。
    """

    user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
