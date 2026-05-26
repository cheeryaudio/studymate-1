# 文献 ORM：元数据、来源、处理状态与分析摘要。

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app.models.task import AgentTask

from sqlalchemy import DateTime, Enum, Float, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class PaperStatus(str, enum.Enum):
    found = "found"
    downloading = "downloading"
    downloaded = "downloaded"
    analyzing = "analyzing"
    pending_review = "pending_review"
    rejected = "rejected"
    preprocessing = "preprocessing"
    pending_vectorize = "pending_vectorize"
    vectorized = "vectorized"


class PaperSource(str, enum.Enum):
    arxiv = "arxiv"
    semanticscholar = "semanticscholar"
    pubmed = "pubmed"
    manual = "manual"


class Paper(Base):
    __tablename__ = "papers"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    title: Mapped[str] = mapped_column(Text, default="")
    authors: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    abstract: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    doi: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    arxiv_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source: Mapped[Optional[PaperSource]] = mapped_column(
        Enum(PaperSource, native_enum=False), nullable=True
    )
    local_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[PaperStatus] = mapped_column(
        Enum(PaperStatus, native_enum=False),
        default=PaperStatus.found,
    )
    relevance_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    analysis_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 该篇向量化时使用的 embed provider/model。切换模型后老向量留在旧集合里。
    embed_provider: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    embed_model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    tasks: Mapped[list["AgentTask"]] = relationship(
        "AgentTask",
        back_populates="paper",
    )
