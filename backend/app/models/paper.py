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
from app.models.ownership import OwnedMixin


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
    openalex = "openalex"
    google_scholar = "google_scholar"
    manual = "manual"


def paper_source_from_raw(raw: object) -> PaperSource:
    """把检索结果里的 source 字符串归一为 PaperSource 枚举（未知回退 arxiv）。
    各源命名不一致（如 semantic_scholar vs semanticscholar），统一在此处理，
    避免在多个建 Paper 的地方重复映射、导致漏判（曾把 openalex 误判成 arxiv）。"""
    s = str(raw or "arxiv").lower()
    if s in ("semantic_scholar", "semanticscholar"):
        return PaperSource.semanticscholar
    if s == "pubmed":
        return PaperSource.pubmed
    if s == "openalex":
        return PaperSource.openalex
    if s in ("google_scholar", "googlescholar", "scholar"):
        return PaperSource.google_scholar
    if s == "manual":
        return PaperSource.manual
    return PaperSource.arxiv


class Paper(Base, OwnedMixin):
    __tablename__ = "papers"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    title: Mapped[str] = mapped_column(Text, default="")
    authors: Mapped[str | None] = mapped_column(Text, nullable=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[PaperSource | None] = mapped_column(
        Enum(PaperSource, native_enum=False), nullable=True
    )
    local_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[PaperStatus] = mapped_column(
        Enum(PaperStatus, native_enum=False),
        default=PaperStatus.found,
        index=True,  # 全站最热过滤列：scheduler 每 60s + RAG + 各种计数都按 status 查
    )
    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    analysis_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 该篇向量化时使用的 embed provider/model。切换模型后老向量留在旧集合里。
    embed_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embed_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 精确记录实际写入的 Qdrant collection（包含 base/contextual 后缀）。
    # 仅 provider/model 不足以在设置变更后重建原集合名。
    embed_collection: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    tasks: Mapped[list[AgentTask]] = relationship(
        "AgentTask",
        back_populates="paper",
    )
