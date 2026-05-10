# 后台定时扫描 pending_vectorize 并触发向量化队列。
from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.orchestrator import Orchestrator
from app.database import AsyncSessionLocal
from app.utils.logger import get_logger

logger = get_logger("scheduler")

_task: asyncio.Task | None = None


async def _scheduler_loop() -> None:
    while True:
        try:
            await _run_pending_vectorization()
        except asyncio.CancelledError:
            logger.info("scheduler: 已停止")
            raise
        except Exception as e:
            logger.error("scheduler error: %s", e, exc_info=True)
        await asyncio.sleep(60)


async def _run_pending_vectorization() -> None:
    async with AsyncSessionLocal() as session:  # type: AsyncSession
        orch = Orchestrator(session)
        stats = await orch.process_pending_queue()
    processed = stats.get("processed", 0)
    failed = stats.get("failed", 0)
    logger.info(
        "scheduler tick: pending_vectorize 处理 processed=%s failed=%s",
        processed,
        failed,
    )


def start_scheduler() -> asyncio.Task:
    """启动每分钟检查一次的队列任务（非阻塞）。"""
    global _task
    if _task is not None and not _task.done():
        return _task
    _task = asyncio.create_task(_scheduler_loop(), name="scholarmind_scheduler")
    return _task


async def stop_scheduler() -> None:
    global _task
    if _task is None or _task.done():
        return
    _task.cancel()
    try:
        await _task
    except asyncio.CancelledError:
        pass
    _task = None
