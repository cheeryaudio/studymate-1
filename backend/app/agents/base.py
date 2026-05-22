# Agent 抽象基类：统一 execute 入口、任务行更新与 create_task 辅助。
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import AgentTask, TaskStatus, TaskType
from app.utils.logger import get_logger

logger = get_logger(__name__)


class BaseAgent(ABC):
    name: str = "base"

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    @abstractmethod
    async def run(self, input: dict) -> dict:
        """子类实现具体逻辑，返回 output_data 字典。"""

    async def execute(self, task: AgentTask) -> dict:
        """统一入口：由 Orchestrator 调用，负责 Task 状态机与 commit。"""
        now = datetime.now(timezone.utc)
        task.status = TaskStatus.running
        task.started_at = now
        task.error_message = None
        await self.db.commit()
        try:
            payload = dict(task.input_data or {})
            payload["_task_id"] = task.id
            result = await self.run(payload)
            task.status = TaskStatus.success
            task.output_data = result
            task.finished_at = datetime.now(timezone.utc)
            return result
        except Exception as e:
            task.status = TaskStatus.failed
            task.error_message = str(e)
            task.finished_at = datetime.now(timezone.utc)
            raise
        finally:
            await self.db.commit()

    async def create_task(
        self,
        task_type: str,
        input_data: dict,
        related_paper_id: str | None = None,
    ) -> AgentTask:
        """创建 Task 记录并 flush（不 commit，由调用方或 execute 决定）。"""
        tt = TaskType(task_type)
        task = AgentTask(
            id=str(uuid.uuid4()),
            task_type=tt,
            status=TaskStatus.pending,
            input_data=input_data,
            related_paper_id=related_paper_id,
        )
        self.db.add(task)
        await self.db.flush()
        await self.db.refresh(task)
        return task

    def log(self, msg: str) -> None:
        logger.info("[%s] %s", self.name, msg)
