# arq 任务队列入口：把阻塞型长任务入队给 worker 处理。
# 队列不可用（redis 挂）时降级为进程内后台任务，保证功能不挂。
from __future__ import annotations

from typing import Any

from arq import create_pool
from arq.connections import RedisSettings

from app.config import get_settings
from app.utils.background import spawn
from app.utils.logger import get_logger

logger = get_logger(__name__)

_pool: Any = None


async def get_arq_pool():
    global _pool
    if _pool is None:
        _pool = await create_pool(RedisSettings.from_dsn(get_settings().REDIS_URL))
    return _pool


async def _enqueue(job_name: str, *args, _fallback, **kwargs) -> None:
    """通用入队：成功则交给 worker；redis 不可用时降级为进程内后台任务
    （_fallback 是一个无参 coroutine 工厂，行为与迁移前的 fire-and-forget 一致）。"""
    try:
        pool = await get_arq_pool()
        await pool.enqueue_job(job_name, *args, **kwargs)
        logger.info("[queue] 已入队 %s args=%s", job_name, args[:2])
    except Exception as e:
        logger.warning("[queue] 入队 %s 失败（%s），降级为进程内后台任务", job_name, e)
        spawn(_fallback(), name=f"queue_fallback:{job_name}")


async def enqueue_full_translation(
    paper_id: str, *, source_lang: str, target_lang: str, mode: str, force: bool
) -> None:
    async def _fb():
        from app.api.translate import perform_full_translation

        await perform_full_translation(
            paper_id,
            source_lang=source_lang,
            target_lang=target_lang,
            mode=mode,
            force=force,
        )

    await _enqueue(
        "translate_paper_job",
        paper_id,
        source_lang=source_lang,
        target_lang=target_lang,
        mode=mode,
        force=force,
        _fallback=_fb,
    )


async def enqueue_download(task_id: str) -> None:
    async def _fb():
        from app.api.tasks import _background_download

        await _background_download(task_id)

    await _enqueue("download_job", task_id, _fallback=_fb)


async def enqueue_preprocess_vectorize(paper_id: str) -> None:
    async def _fb():
        from app.api.papers import _run_preprocess_and_vectorize

        await _run_preprocess_and_vectorize(paper_id)

    await _enqueue("preprocess_vectorize_job", paper_id, _fallback=_fb)


async def enqueue_vectorize_task(task_id: str, paper_id: str) -> None:
    async def _fb():
        from app.api.tasks import _background_vectorize

        await _background_vectorize(task_id, paper_id)

    await _enqueue("vectorize_task_job", task_id, paper_id, _fallback=_fb)


async def enqueue_graph_task(task_id: str, paper_id: str) -> None:
    async def _fb():
        from app.api.graph import _run_graph_task

        await _run_graph_task(task_id, paper_id)

    await _enqueue("graph_task_job", task_id, paper_id, _fallback=_fb)


async def enqueue_extraction(table_id: str, *, only_failed: bool = False) -> None:
    async def _fb():
        from app.api.extractions import perform_extraction

        await perform_extraction(table_id, only_failed=only_failed)

    await _enqueue(
        "extract_table_job", table_id, only_failed=only_failed, _fallback=_fb
    )


async def enqueue_podcast(paper_id: str) -> None:
    async def _fb():
        from app.api.podcasts import perform_podcast

        await perform_podcast(paper_id)

    await _enqueue("podcast_job", paper_id, _fallback=_fb)


async def enqueue_artifact(paper_id: str, kind: str) -> None:
    async def _fb():
        from app.api.artifacts import perform_artifact

        await perform_artifact(paper_id, kind)

    await _enqueue("artifact_job", paper_id, kind, _fallback=_fb)


async def enqueue_analysis(run_id: str) -> None:
    async def _fb():
        from app.api.analysis import perform_analysis

        await perform_analysis(run_id)

    await _enqueue("analysis_job", run_id, _fallback=_fb)


async def enqueue_graph_batch(
    task_ids: list[str], paper_ids: list[str], concurrency: int = 2
) -> None:
    async def _fb():
        from app.api.graph import _run_graph_batch

        await _run_graph_batch(task_ids, paper_ids, concurrency)

    await _enqueue("graph_batch_job", task_ids, paper_ids, concurrency, _fallback=_fb)
