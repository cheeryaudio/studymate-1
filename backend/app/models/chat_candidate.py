# 聊天中的论文候选批次：先展示给用户确认，再按剩余候选创建下载任务。

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CandidateBatchStatus(str, enum.Enum):
    pending = "pending"
    queued = "queued"
    empty = "empty"


class CandidateItemStatus(str, enum.Enum):
    pending = "pending"
    cancelled = "cancelled"
    queued = "queued"


class ChatPaperBatch(Base):
    __tablename__ = "chat_paper_batches"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    assistant_message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    query: Mapped[str] = mapped_column(String(512), default="")
    status: Mapped[CandidateBatchStatus] = mapped_column(
        Enum(CandidateBatchStatus, native_enum=False),
        default=CandidateBatchStatus.pending,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ChatPaperCandidate(Base):
    __tablename__ = "chat_paper_candidates"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    batch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chat_paper_batches.id", ondelete="CASCADE"), index=True
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[CandidateItemStatus] = mapped_column(
        Enum(CandidateItemStatus, native_enum=False),
        default=CandidateItemStatus.pending,
    )
    task_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_tasks.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
