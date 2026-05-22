from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PaperTranslationStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


class PaperTranslationMode(str, enum.Enum):
    free = "free"
    llm = "llm"


class PaperTranslation(Base):
    __tablename__ = "paper_translations"
    __table_args__ = (
        UniqueConstraint("paper_id", "target_lang", name="uq_paper_translation_lang"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False
    )
    source_lang: Mapped[str] = mapped_column(String(16), default="auto")
    target_lang: Mapped[str] = mapped_column(String(16), default="zh")
    mode: Mapped[PaperTranslationMode] = mapped_column(
        Enum(PaperTranslationMode, native_enum=False),
        default=PaperTranslationMode.free,
    )
    status: Mapped[PaperTranslationStatus] = mapped_column(
        Enum(PaperTranslationStatus, native_enum=False),
        default=PaperTranslationStatus.pending,
    )
    body_text_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    translation_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    char_count: Mapped[Optional[int]] = mapped_column(default=None, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

