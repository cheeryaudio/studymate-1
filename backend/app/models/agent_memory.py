# Agent long-term memory: facts, preferences, goals, notes learned across conversations.
from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Enum, Float, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.ownership import OwnedMixin
from app.models.types import JSONColumn


class MemoryKind(str, enum.Enum):
    fact = "fact"  # 关于用户或环境的稳定事实（领域、角色、机构等）
    preference = "preference"  # 用户偏好（语言、回复风格、深度、格式）
    goal = "goal"  # 当前/长期研究方向或项目目标
    note = "note"  # agent 临时记下的笔记（中短期，可被替换）


class AgentMemory(Base, OwnedMixin):
    __tablename__ = "agent_memories"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    kind: Mapped[MemoryKind] = mapped_column(
        Enum(MemoryKind, native_enum=False),
        default=MemoryKind.note,
        index=True,
    )
    content: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSONColumn, default=list)
    source_conversation_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.8)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # 向量是否存到 Qdrant；为空表示尚未或无法 embed（如未配置 EMBED）
    vector_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 自由扩展字段（不强求结构）
    extra: Mapped[dict[str, Any]] = mapped_column(JSONColumn, default=dict)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
