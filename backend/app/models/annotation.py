# 阅读标注：多颜色高亮 + 笔记。
# 用 (page, selection_text, occurrence_index) 在 textLayer 中重新定位，
# 不依赖像素坐标，保证缩放/不同设备下都能命中。
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Annotation(Base):
    __tablename__ = "annotations"
    __table_args__ = (
        Index("ix_annotations_paper_page", "paper_id", "page"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    paper_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("papers.id", ondelete="CASCADE"),
        index=True,
    )
    # 可选：标注归属的工作区（同一论文可在不同工作区有独立标注）
    workspace_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    page: Mapped[int] = mapped_column(Integer)
    # 选中文本原文，用于在 textLayer 中查找
    selection_text: Mapped[str] = mapped_column(Text)
    # 同页同文本出现多次时，标识第几次出现（0 起）
    occurrence_index: Mapped[int] = mapped_column(Integer, default=0)
    # 颜色 token：yellow / green / blue / red / purple / gray
    color: Mapped[str] = mapped_column(String(16), default="yellow")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
