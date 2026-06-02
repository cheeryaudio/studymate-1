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


# ---- 以下阻塞任务后续按 translate_paper_job 同模式迁入队列；现留桩 ----
async def bulk_download_job(ctx, *args, **kwargs):  # TODO: 批量下载迁入队列
    raise NotImplementedError("bulk_download_job 尚未实现")


async def vectorize_job(ctx, *args, **kwargs):  # TODO: 向量化迁入队列
    raise NotImplementedError("vectorize_job 尚未实现")


async def graph_extract_job(ctx, *args, **kwargs):  # TODO: 图谱抽取迁入队列
    raise NotImplementedError("graph_extract_job 尚未实现")


class WorkerSettings:
    # 仅注册已实现的任务，避免误派发到桩函数
    functions = [translate_paper_job]
    redis_settings = RedisSettings.from_dsn(get_settings().REDIS_URL)
    max_jobs = 4          # 同时在跑的任务上限，避免打爆 LLM/embedding
    job_timeout = 3600    # 长文翻译可能很久
    keep_result = 3600
