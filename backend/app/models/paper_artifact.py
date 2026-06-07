from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.types import JSONColumn


class ArtifactKind(str, enum.Enum):
    mindmap = "mindmap"
    flashcards = "flashcards"
    quiz = "quiz"


class ArtifactStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


class PaperArtifact(Base):
    """论文衍生学习产物（思维导图 / 闪卡 / 测验）。content 结构随 kind 不同：
    - mindmap: {title, children:[{title, children:[...]}]}
    - flashcards: [{front, back}]
    - quiz: [{question, options:[...], answer, explanation}]
    """

    __tablename__ = "paper_artifacts"
    __table_args__ = (
        UniqueConstraint("paper_id", "kind", name="uq_paper_artifact_kind"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[ArtifactKind] = mapped_column(Enum(ArtifactKind, native_enum=False))
    status: Mapped[ArtifactStatus] = mapped_column(
        Enum(ArtifactStatus, native_enum=False), default=ArtifactStatus.pending
    )
    content: Mapped[Optional[object]] = mapped_column(JSONColumn, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
