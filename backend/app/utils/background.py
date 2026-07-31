"""fire-and-forget 后台任务的安全启动方式。

`asyncio.create_task(...)` 的返回值如果没人持有，事件循环只保留**弱引用**——
GC 可以在任务跑完之前把它回收掉，任务就这么无声消失了。本项目用它发长任务通知、
跑定时调度，症状会是"偶尔不发通知""调度偶尔不触发"这种最难查的间歇性问题。

统一走 spawn()：内部持一个强引用集合，任务结束后自动移除，并把异常打进日志
（裸 create_task 的异常在没人 await 时只会在解释器退出时打一句 warning）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

from app.utils.logger import get_logger

logger = get_logger(__name__)

#: 强引用池，防止任务被 GC；任务完成后由 done callback 移除
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def spawn(
    coro: Coroutine[Any, Any, Any], *, name: str | None = None
) -> asyncio.Task[Any]:
    """启动一个后台任务并保证它活到跑完。"""
    task = asyncio.create_task(coro, name=name)
    _BACKGROUND_TASKS.add(task)

    def _done(t: asyncio.Task[Any]) -> None:
        _BACKGROUND_TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.warning("[background] 任务 %s 抛异常：%s", t.get_name(), exc)

    task.add_done_callback(_done)
    return task


def pending_count() -> int:
    """当前在跑的后台任务数（自检/诊断用）。"""
    return len(_BACKGROUND_TASKS)
