from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.types import JSONColumn


class PodcastStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


class PaperPodcast(Base):
    """论文播客讲解（NotebookLM 式音频概览）：双人对话脚本 + 合成音频。"""

    __tablename__ = "paper_podcasts"
    __table_args__ = (
        UniqueConstraint("paper_id", name="uq_paper_podcast"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[PodcastStatus] = mapped_column(
        Enum(PodcastStatus, native_enum=False), default=PodcastStatus.pending
    )
    # 双人对话脚本：list[{speaker, text}]
    script: Mapped[Optional[list]] = mapped_column(JSONColumn, nullable=True)
    audio_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
