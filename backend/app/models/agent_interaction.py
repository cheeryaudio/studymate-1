# 聊天 Agent 的计划与工具事件，支撑 ask / plan / agent 模式的结构化展示。

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.types import JSONColumn


class AgentPlanStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    completed = "completed"
    failed = "failed"


class AgentEventType(str, enum.Enum):
    tool_call = "tool_call"
    tool_result = "tool_result"
    confirmation_required = "confirmation_required"


class ChatAgentPlan(Base):
    __tablename__ = "chat_agent_plans"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    assistant_message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(32), default="plan")
    goal: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[AgentPlanStatus] = mapped_column(
        Enum(AgentPlanStatus, native_enum=False),
        default=AgentPlanStatus.pending,
    )
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONColumn, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ChatAgentEvent(Base):
    __tablename__ = "chat_agent_events"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    assistant_message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    event_type: Mapped[AgentEventType] = mapped_column(
        Enum(AgentEventType, native_enum=False),
    )
    title: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(32), default="pending")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONColumn, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
