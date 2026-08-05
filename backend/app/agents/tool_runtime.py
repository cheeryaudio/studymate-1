"""Shared runtime contracts for agent tool execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class PlanItem:
    """任务清单中的一项。Allen 通过 update_task_plan 工具操作。"""

    content: str  # 祈使式描述："调研 RAG 的 5 个变体"
    active_form: str  # 进行时描述："正在调研 RAG 的 5 个变体"（前端展示用）
    status: str  # pending | in_progress | completed


@dataclass
class TaskPlan:
    items: list[PlanItem] = field(default_factory=list)
    last_updated_step: int = 0


@dataclass
class AgentContext:
    session: AsyncSession
    conversation_id: str
    assistant_message_id: str
    user_message: str
    literature_sources: list[str]
    background_tasks: BackgroundTasks
    # delegate_subtask 递归深度。0=主 agent；1=子；2 已封顶。
    depth: int = 0
    # 本轮（单个 user 消息触发的 agent 循环）的任务清单；agent_loop 在循环开始时
    # 重置为空，update_task_plan 工具写入；_build_decision_messages 每轮注入到提示。
    task_plan: TaskPlan | None = None


@dataclass
class ToolResult:
    ok: bool
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    sse_events: list[dict[str, Any]] = field(default_factory=list)
