"""Shared helpers for agent tool implementations."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.paper import Paper
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")
BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent


def _fire_and_forget(
    coro: Awaitable[Any], *, label: str = "background"
) -> asyncio.Task:
    """立即在当前 event loop 起一个任务执行 coro，不阻塞调用方。

    用来替代 FastAPI BackgroundTasks.add_task 在 SSE 流式工具里使用——
    FastAPI 的 background tasks 直到响应关闭才触发，而 SSE 流要在 agent 整个回合都不关闭。
    用 asyncio.create_task 则任务马上跟着 agent_loop 并发跑，wait_for_paper_pipeline
    才能在同一回合里看到任务完成。
    """
    task = asyncio.create_task(coro)

    def _on_done(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc:
            logger.warning("[%s] background task raised: %s", label, exc, exc_info=exc)

    task.add_done_callback(_on_done)
    return task


async def _find_paper(session: AsyncSession, paper_id: str) -> Paper | None:
    return await session.get(Paper, paper_id.strip())
