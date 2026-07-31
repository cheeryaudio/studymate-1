# Agent 任务 ORM：类型、状态、输入输出 JSON 与时间戳。

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.ownership import OwnedMixin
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
    retrying = "retrying"  # 外部调用瞬时失败、正在退避重试中（用于前端区分"卡住"）
    success = "success"
    failed = "failed"


class AgentTask(Base, OwnedMixin):
    __tablename__ = "agent_tasks"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    task_type: Mapped[TaskType] = mapped_column(
        Enum(TaskType, native_enum=False),
        index=True,  # scheduler 每 tick 按 (task_type, status, started_at) 扫全表
    )
    status: Mapped[TaskStatus] = mapped_column(
        Enum(TaskStatus, native_enum=False),
        default=TaskStatus.pending,
        index=True,
    )
    input_data: Mapped[dict[str, Any] | None] = mapped_column(JSONColumn, nullable=True)
    output_data: Mapped[dict[str, Any] | None] = mapped_column(
        JSONColumn, nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 重试可观测性：累计已发生的重试次数 + 下次重试预计时间（供前端显示"重试中 (n)·约 Ns 后"）
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    related_paper_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("papers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,  # orphan 检测的 NOT EXISTS 相关子查询按此列关联
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    paper: Mapped[Optional["Paper"]] = relationship(
        "Paper",
        back_populates="tasks",
    )


# 调度代码中使用的别名（与 Agent 基类命名一致）
Task = AgentTask
