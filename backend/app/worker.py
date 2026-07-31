# arq worker：把阻塞型长任务移出请求路径。
# 启动：arq app.worker.WorkerSettings（见 docker-compose 的 worker 服务）。
# 翻译为参考实现；批量下载/向量化/图谱抽取先留 TODO 桩，后续按同模式迁入。
from __future__ import annotations

from arq.connections import RedisSettings

from app.config import get_settings, reload_settings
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

    logger.info(
        "[worker] translate_paper_job paper=%s mode=%s force=%s", paper_id, mode, force
    )
    await perform_full_translation(
        paper_id,
        source_lang=source_lang,
        target_lang=target_lang,
        mode=mode,
        force=force,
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


async def graph_batch_job(
    ctx, task_ids: list[str], paper_ids: list[str], concurrency: int = 2
) -> None:
    from app.api.graph import _run_graph_batch

    logger.info("[worker] graph_batch_job n=%s", len(task_ids))
    await _run_graph_batch(task_ids, paper_ids, concurrency)


async def extract_table_job(ctx, table_id: str, *, only_failed: bool = False) -> None:
    """结构化抽取表：对 论文 × 列 逐格抽取（grounding 走 RAG/正文缓存）。"""
    from app.api.extractions import perform_extraction

    logger.info(
        "[worker] extract_table_job table=%s only_failed=%s", table_id, only_failed
    )
    await perform_extraction(table_id, only_failed=only_failed)


async def podcast_job(ctx, paper_id: str) -> None:
    """论文播客讲解：LLM 双人脚本 → 逐句 TTS → WAV 拼接。"""
    from app.api.podcasts import perform_podcast

    logger.info("[worker] podcast_job paper=%s", paper_id)
    await perform_podcast(paper_id)


async def artifact_job(ctx, paper_id: str, kind: str) -> None:
    """论文衍生学习产物（思维导图 / 闪卡 / 测验）。"""
    from app.api.artifacts import perform_artifact

    logger.info("[worker] artifact_job paper=%s kind=%s", paper_id, kind)
    await perform_artifact(paper_id, kind)


async def analysis_job(ctx, run_id: str) -> None:
    """研究分析（观点共识 / 研究空白）。"""
    from app.api.analysis import perform_analysis

    logger.info("[worker] analysis_job run=%s", run_id)
    await perform_analysis(run_id)


def _embed_signature(settings) -> tuple[object, ...]:
    return (
        settings.EMBED_PROVIDER,
        settings.EMBED_CONNECTION_MODE,
        settings.EMBED_BASE_URL,
        settings.EMBED_API_KEY,
        settings.EMBED_MODEL,
        settings.EMBED_MAX_CONCURRENCY,
        settings.RAG_CONTEXTUAL_CHUNKS,
        settings.QDRANT_COLLECTION,
        settings.QDRANT_URL,
    )


async def _refresh_runtime_providers() -> None:
    """worker 是独立进程，每个 job 开始前刷新共享 .env 与激活 LLM。

    新 job 应看到 API 侧最新 embedding 配置；已经运行的向量化 job 持有自己的 provider/
    collection 快照，不受刷新影响。
    """
    before = get_settings()
    before_embed = _embed_signature(before)
    after = reload_settings()
    if _embed_signature(after) != before_embed:
        from app.providers.registry import get_embed_provider

        get_embed_provider.cache_clear()
        logger.info("[worker] 已刷新 embedding 配置缓存")

    try:
        from app.providers.active_llm import load_active_llm_from_db

        await load_active_llm_from_db()
    except Exception as e:
        logger.warning("[worker] 刷新激活 LLM 预设失败（回落 .env）：%s", e)


async def on_startup(ctx) -> None:
    # worker 没有请求上下文，钩子在这里是惰性的（current_user_id 恒为 None，不过滤）；
    # 但装上之后，用 app.scope.user_scope() 包起来的任务就能给新行打上归属。
    from app.scope import install_scope_hooks

    install_scope_hooks()
    await _refresh_runtime_providers()


async def on_job_start(ctx) -> None:
    await _refresh_runtime_providers()


class WorkerSettings:
    functions = [
        translate_paper_job,
        download_job,
        preprocess_vectorize_job,
        vectorize_task_job,
        graph_task_job,
        graph_batch_job,
        extract_table_job,
        podcast_job,
        artifact_job,
        analysis_job,
    ]
    on_startup = on_startup
    on_job_start = on_job_start
    redis_settings = RedisSettings.from_dsn(get_settings().REDIS_URL)
    max_jobs = 4  # 同时在跑的任务上限，避免打爆 LLM/embedding
    job_timeout = 3600  # 长任务（长文翻译/大文件向量化）可能很久
    keep_result = 3600
