# Agent 抽象基类：统一 execute 入口、任务行更新与 create_task 辅助。
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models.task import AgentTask, TaskStatus, TaskType
from app.utils.logger import get_logger
from app.utils.retry import RetryEvent, reset_retry_reporter, set_retry_reporter

logger = get_logger(__name__)


def _make_task_retry_reporter(task_id: str):
    """生成重试上报器：把外部调用的重试进度写进该 task 行（独立 session，不干扰
    agent 主事务），让前端轮询任务时看到「重试中 (n)」而非误以为卡死。"""

    async def _report(ev: RetryEvent) -> None:
        try:
            async with AsyncSessionLocal() as s:
                t = await s.get(AgentTask, task_id)
                if t is None or t.status in (TaskStatus.success, TaskStatus.failed):
                    return
                t.status = TaskStatus.retrying
                t.retry_count = ev.attempt
                t.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=ev.delay)
                t.error_message = (
                    f"重试中 ({ev.attempt}/{max(0, ev.max_attempts - 1)})"
                    f"{('·' + ev.label) if ev.label else ''}：{ev.error}"
                )
                await s.commit()
        except Exception as e:  # noqa: BLE001 - 上报失败不应影响主流程
            logger.warning("[%s] retry reporter update failed: %s", task_id, e)

    return _report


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
        task.next_retry_at = None
        await self.db.commit()
        # 在本 task 执行期间挂上重试上报器：run() 内任何经 retry_async 的外部调用重试时，
        # 会把进度写进该 task 行（独立 session），前端轮询即可看到「重试中」。
        token = set_retry_reporter(_make_task_retry_reporter(task.id))
        try:
            payload = dict(task.input_data or {})
            payload["_task_id"] = task.id
            result = await self.run(payload)
            task.status = TaskStatus.success
            task.output_data = result
            task.error_message = None
            task.next_retry_at = None
            task.finished_at = datetime.now(timezone.utc)
            return result
        except Exception as e:
            task.status = TaskStatus.failed
            task.error_message = str(e)
            task.finished_at = datetime.now(timezone.utc)
            raise
        finally:
            reset_retry_reporter(token)
            # 终态(success/failed) 只更新被修改的列；retry_count 由 reporter 在独立 session
            # 写入，主 session 未标脏不会在此被覆盖，故无需 refresh。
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
