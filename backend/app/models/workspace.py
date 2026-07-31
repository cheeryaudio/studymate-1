# 研究工作区：一个工作区 = 一个研究任务，作为阅读 / 写作 / 实验 / 多媒体的容器。
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.ownership import OwnedMixin


class Workspace(Base, OwnedMixin):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    # 研究主题陈述（一句话），用来给 Allen 提供上下文
    research_question: Mapped[str] = mapped_column(Text, default="")
    # 关联的 Allen 对话；首次进入时延迟创建
    chat_conversation_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkspacePaper(Base):
    """工作区与论文的多对多结合；role 标注论文在该研究中的定位。"""

    __tablename__ = "workspace_papers"
    __table_args__ = (
        UniqueConstraint("workspace_id", "paper_id", name="uq_workspace_papers_pair"),
    )

    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    paper_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("papers.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    # 在该研究中的角色：reference（背景） / baseline / related / cited
    role: Mapped[str] = mapped_column(String(16), default="reference")
    note: Mapped[str] = mapped_column(Text, default="")
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
