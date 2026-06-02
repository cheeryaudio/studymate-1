# arq 任务队列入口：把阻塞型长任务入队给 worker 处理。
# 队列不可用（redis 挂）时降级为进程内后台任务，保证功能不挂。
from __future__ import annotations

import asyncio
from typing import Any

from arq import create_pool
from arq.connections import RedisSettings

from app.config import get_settings
from app.utils.logger import get_logger

logger = get_logger(__name__)

_pool: Any = None


async def get_arq_pool():
    global _pool
    if _pool is None:
        _pool = await create_pool(RedisSettings.from_dsn(get_settings().REDIS_URL))
    return _pool


async def enqueue_full_translation(
    paper_id: str, *, source_lang: str, target_lang: str, mode: str, force: bool
) -> None:
    try:
        pool = await get_arq_pool()
        await pool.enqueue_job(
            "translate_paper_job",
            paper_id,
            source_lang=source_lang,
            target_lang=target_lang,
            mode=mode,
            force=force,
        )
        logger.info("[queue] 已入队翻译任务 paper=%s", paper_id)
    except Exception as e:  # redis 不可用等 → 降级为进程内后台任务
        logger.warning("[queue] 入队失败（%s），降级为进程内后台任务", e)
        from app.api.translate import perform_full_translation

        asyncio.create_task(
            perform_full_translation(
                paper_id,
                source_lang=source_lang,
                target_lang=target_lang,
                mode=mode,
                force=force,
            )
        )
