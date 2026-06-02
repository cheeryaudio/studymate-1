# arq worker：把阻塞型长任务移出请求路径。
# 启动：arq app.worker.WorkerSettings（见 docker-compose 的 worker 服务）。
# 翻译为参考实现；批量下载/向量化/图谱抽取先留 TODO 桩，后续按同模式迁入。
from __future__ import annotations

from arq.connections import RedisSettings

from app.config import get_settings
from app.utils.logger import get_logger

logger = get_logger(__name__)


async def translate_paper_job(
    ctx,
    paper_id: str,
    *,
    source_lang: str = "auto",
    target_lang: str = "zh",
    mode: str = "free",
    force: bool = False,
) -> None:
    """参考实现：全文翻译。复用 API 层抽出的核心逻辑（自管 session、写回状态）。"""
    from app.api.translate import perform_full_translation

    logger.info("[worker] translate_paper_job paper=%s mode=%s force=%s", paper_id, mode, force)
    await perform_full_translation(
        paper_id, source_lang=source_lang, target_lang=target_lang, mode=mode, force=force
    )


# ---- 下载 / 向量化 / 图谱：调用既有核心函数（各自开 session + 维护 AgentTask 状态）----

async def download_job(ctx, task_id: str) -> None:
    from app.api.tasks import _background_download

    logger.info("[worker] download_job task=%s", task_id)
    await _background_download(task_id)


async def preprocess_vectorize_job(ctx, paper_id: str) -> None:
    """整条预处理→向量化→图谱流水线（与 fire-and-forget 时一致）。"""
    from app.api.papers import _run_preprocess_and_vectorize

    logger.info("[worker] preprocess_vectorize_job paper=%s", paper_id)
    await _run_preprocess_and_vectorize(paper_id)


async def vectorize_task_job(ctx, task_id: str, paper_id: str) -> None:
    from app.api.tasks import _background_vectorize

    logger.info("[worker] vectorize_task_job task=%s paper=%s", task_id, paper_id)
    await _background_vectorize(task_id, paper_id)


async def graph_task_job(ctx, task_id: str, paper_id: str) -> None:
    from app.api.graph import _run_graph_task

    logger.info("[worker] graph_task_job task=%s paper=%s", task_id, paper_id)
    await _run_graph_task(task_id, paper_id)


async def graph_batch_job(ctx, task_ids: list[str], paper_ids: list[str], concurrency: int = 2) -> None:
    from app.api.graph import _run_graph_batch

    logger.info("[worker] graph_batch_job n=%s", len(task_ids))
    await _run_graph_batch(task_ids, paper_ids, concurrency)


class WorkerSettings:
    functions = [
        translate_paper_job,
        download_job,
        preprocess_vectorize_job,
        vectorize_task_job,
        graph_task_job,
        graph_batch_job,
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().REDIS_URL)
    max_jobs = 4          # 同时在跑的任务上限，避免打爆 LLM/embedding
    job_timeout = 3600    # 长任务（长文翻译/大文件向量化）可能很久
    keep_result = 3600
