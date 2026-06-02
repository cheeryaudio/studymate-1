# Agent 任务 ORM：类型、状态、输入输出 JSON 与时间戳。

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.types import JSONColumn

if TYPE_CHECKING:
    from app.models.paper import Paper


class TaskType(str, enum.Enum):
    search = "search"
    download = "download"
    analyze = "analyze"
    preprocess = "preprocess"
    vectorize = "vectorize"
    graph = "graph"


class TaskStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    success = "success"
    failed = "failed"


class AgentTask(Base):
    __tablename__ = "agent_tasks"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    task_type: Mapped[TaskType] = mapped_column(
        Enum(TaskType, native_enum=False),
    )
    status: Mapped[TaskStatus] = mapped_column(
        Enum(TaskStatus, native_enum=False),
        default=TaskStatus.pending,
    )
    input_data: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONColumn, nullable=True)
    output_data: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONColumn, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    related_paper_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("papers.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    paper: Mapped[Optional["Paper"]] = relationship(
        "Paper",
        back_populates="tasks",
    )


# 调度代码中使用的别名（与 Agent 基类命名一致）
Task = AgentTask
