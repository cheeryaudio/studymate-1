from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.ownership import OwnedMixin
from app.models.types import JSONColumn


class ExtractionStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"
    partial = "partial"  # 仅表级：部分单元格失败


class ExtractionTable(Base, OwnedMixin):
    """结构化抽取表（Elicit 式综述矩阵）：一组论文 × 一组用户自定义列。

    columns 形如 [{"key": "sample_size", "name": "样本量", "prompt": "该研究的样本量是多少？"}]，
    每个单元格由 ExtractionCell 承载，便于增量落盘 + 前端轮询进度。
    """

    __tablename__ = "extraction_tables"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(String(200), default="未命名抽取表")
    # 纳入抽取的论文（有序）：JSON list[str]
    paper_ids: Mapped[list] = mapped_column(JSONColumn, default=list)
    # 用户定义的列：list[{key, name, prompt}]
    columns: Mapped[list] = mapped_column(JSONColumn, default=list)
    status: Mapped[ExtractionStatus] = mapped_column(
        Enum(ExtractionStatus, native_enum=False),
        default=ExtractionStatus.pending,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ExtractionCell(Base):
    """单元格：(表, 论文, 列) 的抽取结果 + 证据片段。"""

    __tablename__ = "extraction_cells"
    __table_args__ = (
        UniqueConstraint(
            "table_id", "paper_id", "column_key", name="uq_extraction_cell"
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    table_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("extraction_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False
    )
    column_key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 证据片段：list[{text, paper_id, score}]，供前端点开单元格回看原文
    evidence: Mapped[list | None] = mapped_column(JSONColumn, nullable=True)
    status: Mapped[ExtractionStatus] = mapped_column(
        Enum(ExtractionStatus, native_enum=False),
        default=ExtractionStatus.pending,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
