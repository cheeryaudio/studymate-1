# 文献主题（领域）：用户初始化或 agent 自动创建；论文按主题分类避免跨领域污染。
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.ownership import OwnedMixin


class Topic(Base, OwnedMixin):
    __tablename__ = "topics"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    # 显示名（唯一），保留中文/英文，限 80 字符
    name: Mapped[str] = mapped_column(String(80), unique=True)
    # url-safe 标识，便于前端 / agent 引用；可以等同 name 的 slugify
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    # 卡片标识用的颜色（hex 不含 #；前端拼）
    color: Mapped[str] = mapped_column(String(8), default="999999")
    # 是 agent 自动创建（待用户审核）还是用户主动定义
    is_auto: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PaperTopic(Base):
    """论文与主题的多对多结合；relevance 是 agent 归类时的置信度。"""

    __tablename__ = "paper_topics"
    __table_args__ = (
        UniqueConstraint("paper_id", "topic_id", name="uq_paper_topics_pair"),
    )

    paper_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("papers.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    topic_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("topics.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    # 0-1 LLM 归类置信度；用户手动加则置 1.0
    relevance: Mapped[float] = mapped_column(Float, default=1.0)
    # 哪个 agent / 哪次操作分类了它（便于审计：'user'|'auto'|'migrated'）
    source: Mapped[str] = mapped_column(String(16), default="user")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
