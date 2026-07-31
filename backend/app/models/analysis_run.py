from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.ownership import OwnedMixin
from app.models.types import JSONColumn


class AnalysisKind(str, enum.Enum):
    consensus = "consensus"  # 观点共识度量（Consensus 式）
    gap = "gap"  # 研究空白检测（SciSpace 式）


class AnalysisStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"


class AnalysisRun(Base, OwnedMixin):
    """库/问题级分析任务（共识度量 / 研究空白）。result 结构随 kind 不同：
    - consensus: {meter:{support,oppose,neutral,unclear}, summary, papers:[{paper_id,title,stance,reason}]}
    - gap: {gaps:[{title, detail}], summary, based_on_papers}
    """

    __tablename__ = "analysis_runs"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    kind: Mapped[AnalysisKind] = mapped_column(Enum(AnalysisKind, native_enum=False))
    query: Mapped[str] = mapped_column(
        Text, default=""
    )  # consensus 的问题 / gap 的主题（可空）
    topic_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[AnalysisStatus] = mapped_column(
        Enum(AnalysisStatus, native_enum=False), default=AnalysisStatus.pending
    )
    result: Mapped[object | None] = mapped_column(JSONColumn, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
