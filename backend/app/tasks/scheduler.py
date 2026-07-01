# 后台定时扫描 pending_vectorize 并触发向量化队列。
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.analyze_agent import AnalyzeAgent
from app.agents.download_agent import DownloadAgent
from app.agents.graph_agent import GraphAgent
from app.agents.orchestrator import Orchestrator
from app.agents.preprocess_agent import PreprocessAgent
from app.agents.vectorize_agent import VectorizeAgent
from app.database import AsyncSessionLocal
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.utils.logger import get_logger
from app.utils.paper_delete import mark_paper_failed
from app.utils.retry import is_transient

logger = get_logger("scheduler")

# 恢复类任务（卡住/孤儿论文重跑下载/分析/向量化）的并发闸门。
# 每个恢复协程会开一条 DB 连接并跨多秒 LLM 调用持有它；一次 tick 若发现 N 篇卡住，
# 不限并发地 create_task 会瞬间占满连接池（pool_size+overflow）。限到 3 与主向量化一致。
_RECOVERY_SEM = asyncio.Semaphore(3)


async def _spawn_bounded(coro_fn, paper_id: str) -> None:
    async with _RECOVERY_SEM:
        await coro_fn(paper_id)


async def _reset_to_pending_vectorize(paper_id: str) -> None:
    """把论文退回 pending_vectorize，让主调度循环下一轮自动重试向量化。"""
    try:
        async with AsyncSessionLocal() as db:
            paper = await db.get(Paper, paper_id)
            if paper is not None:
                paper.status = PaperStatus.pending_vectorize
                paper.updated_at = datetime.now(timezone.utc)
                await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("退回 pending_vectorize 失败 paper_id=%s: %s", paper_id, e)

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
        r = await session.execute(
            select(Paper.id).where(Paper.status == PaperStatus.pending_vectorize)
        )
        ids = [row[0] for row in r.all()]

    sem = asyncio.Semaphore(3)
    processed = 0
    failed = 0

    async def _one(paper_id: str) -> None:
        nonlocal processed, failed
        async with sem:
            try:
                async with AsyncSessionLocal() as s2:
                    orch = Orchestrator(s2)
                    await orch.dispatch_vectorize(paper_id)
                processed += 1
            except Exception as e:
                failed += 1
                logger.warning("scheduler vectorize fail paper_id=%s err=%s", paper_id, e)
                return

            try:
                async with AsyncSessionLocal() as s3:
                    graph_agent = GraphAgent(s3)
                    graph_task = await graph_agent.create_task(
                        "graph", {"paper_id": paper_id}, paper_id
                    )
                    await s3.commit()
                    await graph_agent.execute(graph_task)
                    logger.info("图谱提取完成 paper_id=%s", paper_id)
            except Exception as e:
                logger.warning(
                    "图谱提取失败（不影响向量化结果）paper_id=%s: %s",
                    paper_id,
                    e,
                )

    await asyncio.gather(*[_one(pid) for pid in ids], return_exceptions=True)

    async with AsyncSessionLocal() as session:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        stuck_result = await session.execute(
            select(Paper.id).where(
                Paper.status == PaperStatus.preprocessing,
                Paper.updated_at < cutoff,
            )
        )
        stuck_ids = [row[0] for row in stuck_result.fetchall()]
    if stuck_ids:
        logger.info("发现 %s 篇卡住的预处理文献，重新触发", len(stuck_ids))
        for pid in stuck_ids:
            asyncio.create_task(_spawn_bounded(_run_preprocess_and_vectorize_standalone, pid))

    async with AsyncSessionLocal() as session:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        stuck_dl_result = await session.execute(
            select(Paper.id).where(
                Paper.status == PaperStatus.downloading,
                Paper.updated_at < cutoff,
            )
        )
        stuck_dl_ids = [row[0] for row in stuck_dl_result.fetchall()]
    if stuck_dl_ids:
        logger.info("发现 %s 篇卡住的下载文献，自动重试下载", len(stuck_dl_ids))
        for pid in stuck_dl_ids:
            asyncio.create_task(_spawn_bounded(_run_stuck_download_recover, pid))

    # 卡住的 analyzing 论文：重跑分析；若仍失败则置 rejected
    async with AsyncSessionLocal() as session:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        stuck_an_result = await session.execute(
            select(Paper.id).where(
                Paper.status == PaperStatus.analyzing,
                Paper.updated_at < cutoff,
            )
        )
        stuck_an_ids = [row[0] for row in stuck_an_result.fetchall()]
    if stuck_an_ids:
        logger.info("发现 %s 篇卡住的分析任务，自动重试", len(stuck_an_ids))
        for pid in stuck_an_ids:
            asyncio.create_task(_spawn_bounded(_run_stuck_analyze_recover, pid))

    # 下载完了但从来没启动 analyze（孤儿 downloaded paper）：自动接入流水线。
    # 触发条件：status=downloaded AND updated_at < 5min前 AND 没有 analyze task。
    # 一次最多挑 5 篇避免一轮 tick 同时压上 N 个 LLM 调用打爆 provider。
    async with AsyncSessionLocal() as session:
        cutoff_dl = datetime.now(timezone.utc) - timedelta(minutes=5)
        orphan_dl_result = await session.execute(
            select(Paper.id)
            .where(
                Paper.status == PaperStatus.downloaded,
                Paper.updated_at < cutoff_dl,
                ~exists().where(
                    (AgentTask.related_paper_id == Paper.id)
                    & (AgentTask.task_type == TaskType.analyze)
                ),
            )
            .limit(5)
        )
        orphan_dl_ids = [row[0] for row in orphan_dl_result.fetchall()]
    if orphan_dl_ids:
        logger.info(
            "发现 %s 篇已下载但从未分析的论文，自动启动 analyze（每 tick 最多 5 篇）",
            len(orphan_dl_ids),
        )
        for pid in orphan_dl_ids:
            asyncio.create_task(_spawn_bounded(_run_orphan_downloaded_analyze, pid))

    await _cleanup_stale_tasks()

    logger.info(
        "scheduler tick: pending_vectorize 处理 processed=%s failed=%s",
        processed,
        failed,
    )


async def _run_preprocess_and_vectorize_standalone(paper_id: str) -> None:
    try:
        async with AsyncSessionLocal() as db:
            preprocess_agent = PreprocessAgent(db)
            pre_task = await preprocess_agent.create_task(
                "preprocess", {"paper_id": paper_id}, paper_id
            )
            await db.commit()
            await preprocess_agent.execute(pre_task)
            logger.info("[preprocess] 预处理完成 paper_id=%s", paper_id)
    except Exception as e:
        logger.error("[preprocess] 预处理失败 paper_id=%s: %s", paper_id, e)
        # 标记 failed，避免下一次 scheduler tick 又把这个 paper 当 stuck 重启
        await mark_paper_failed(paper_id, f"preprocess: {e}")
        return

    try:
        async with AsyncSessionLocal() as db:
            vectorize_agent = VectorizeAgent(db)
            vec_task = await vectorize_agent.create_task(
                "vectorize", {"paper_id": paper_id}, paper_id
            )
            await db.commit()
            await vectorize_agent.execute(vec_task)
            logger.info("向量化完成 paper_id=%s", paper_id)
    except Exception as e:
        # 瞬时失败（供应商限额/超时/Qdrant 暂时不可用等）：embed 已在 provider 层做过
        # 多次长退避重试仍未成功，说明是较持久的外部问题——不要永久标失败，
        # 而是退回 pending_vectorize，由主调度循环每 60s 自动再试，待限额恢复后成功。
        # 仅永久错误（未配置 embedder、chunks 缺失等）才真正标失败。
        if is_transient(e):
            logger.warning(
                "向量化瞬时失败 paper_id=%s，退回 pending_vectorize 待下轮重试: %s",
                paper_id, e,
            )
            await _reset_to_pending_vectorize(paper_id)
        else:
            logger.error("向量化永久失败 paper_id=%s: %s", paper_id, e)
            await mark_paper_failed(paper_id, f"vectorize: {e}")
        return

    try:
        async with AsyncSessionLocal() as db:
            graph_agent = GraphAgent(db)
            graph_task = await graph_agent.create_task(
                "graph", {"paper_id": paper_id}, paper_id
            )
            await db.commit()
            await graph_agent.execute(graph_task)
            logger.info("[graph] 图谱提取完成 paper_id=%s", paper_id)
    except Exception as e:
        logger.warning("图谱提取失败（不影响入库）paper_id=%s: %s", paper_id, e)


async def _run_stuck_download_recover(paper_id: str) -> None:
    try:
        async with AsyncSessionLocal() as db:
            paper = await db.get(Paper, paper_id)
            if paper is None:
                return

            download_agent = DownloadAgent(db)
            dl_task = await download_agent.create_task(
                "download",
                {
                    "paper_id": paper_id,
                    "arxiv_id": paper.arxiv_id,
                    "url": paper.url,
                    "doi": paper.doi,
                    "source": paper.source.value if paper.source else "arxiv",
                    "stuck_recover": True,
                },
                related_paper_id=paper_id,
            )
            await db.commit()
            await download_agent.execute(dl_task)
            logger.info("[download] 自动修复下载成功 paper_id=%s", paper_id)
    except Exception as e:
        logger.warning("[download] 自动修复下载失败 paper_id=%s err=%s", paper_id, e)
        async with AsyncSessionLocal() as db2:
            paper2 = await db2.get(Paper, paper_id)
            if paper2:
                paper2.status = PaperStatus.rejected
                paper2.updated_at = datetime.now(timezone.utc)
                await db2.commit()
        return

    try:
        async with AsyncSessionLocal() as db:
            analyze_agent = AnalyzeAgent(db)
            ana_task = await analyze_agent.create_task(
                "analyze",
                {"paper_id": paper_id, "stuck_recover": True},
                related_paper_id=paper_id,
            )
            await db.commit()
            out = await analyze_agent.execute(ana_task)
            score = float(out.get("relevance_score", 0.0))
            paper = await db.get(Paper, paper_id)
            if paper:
                paper.status = (
                    PaperStatus.pending_review if score >= 0.6 else PaperStatus.rejected
                )
                paper.updated_at = datetime.now(timezone.utc)
                await db.commit()
            logger.info(
                "[analyze] 自动修复分析完成 paper_id=%s score=%.2f", paper_id, score
            )
    except Exception as e:
        logger.warning("[analyze] 自动修复分析失败 paper_id=%s err=%s", paper_id, e)
        async with AsyncSessionLocal() as db2:
            paper2 = await db2.get(Paper, paper_id)
            if paper2:
                paper2.status = PaperStatus.rejected
                paper2.updated_at = datetime.now(timezone.utc)
                await db2.commit()


async def _run_orphan_downloaded_analyze(paper_id: str) -> None:
    """status=downloaded 且无 analyze task 的 paper：只跑 analyze（PDF 已在本地）。
    不像 _run_stuck_download_recover，不会重新下载——避免对已成功下载的论文
    因网络偶发问题再次失败而错判 rejected。
    """
    try:
        async with AsyncSessionLocal() as db:
            paper = await db.get(Paper, paper_id)
            if paper is None or paper.status != PaperStatus.downloaded:
                return
            paper.status = PaperStatus.analyzing
            paper.updated_at = datetime.now(timezone.utc)
            await db.commit()

            analyze_agent = AnalyzeAgent(db)
            ana_task = await analyze_agent.create_task(
                "analyze",
                {"paper_id": paper_id, "orphan_recover": True},
                related_paper_id=paper_id,
            )
            await db.commit()
            out = await analyze_agent.execute(ana_task)
            score = float(out.get("relevance_score", 0.0))
            p = await db.get(Paper, paper_id)
            if p:
                p.status = (
                    PaperStatus.pending_review if score >= 0.6 else PaperStatus.rejected
                )
                p.updated_at = datetime.now(timezone.utc)
                await db.commit()
            logger.info(
                "[analyze orphan] 自动分析完成 paper_id=%s score=%.2f → %s",
                paper_id, score, p.status.value if p else "?",
            )
    except Exception as e:
        logger.warning("[analyze orphan] 失败 paper_id=%s: %s", paper_id, e)
        # 失败时回滚到 downloaded，等下一轮 tick 重试；不直接标 rejected
        async with AsyncSessionLocal() as db2:
            p2 = await db2.get(Paper, paper_id)
            if p2 and p2.status == PaperStatus.analyzing:
                p2.status = PaperStatus.downloaded
                p2.updated_at = datetime.now(timezone.utc)
                await db2.commit()


async def _run_stuck_analyze_recover(paper_id: str) -> None:
    """卡住的 analyzing 论文：先把 status 拉回 downloaded 再重新跑 analyze。"""
    try:
        async with AsyncSessionLocal() as db:
            paper = await db.get(Paper, paper_id)
            if paper is None:
                return
            if paper.status != PaperStatus.analyzing:
                return  # 已经被其他流程改了，不重复处理
            # 把 paper 状态拉回 downloaded 让 analyze 重新评分
            paper.status = PaperStatus.downloaded
            paper.updated_at = datetime.now(timezone.utc)
            await db.commit()
    except Exception as e:
        logger.warning("[analyze recover] 重置状态失败 paper_id=%s: %s", paper_id, e)
        return

    try:
        async with AsyncSessionLocal() as db:
            paper = await db.get(Paper, paper_id)
            if paper is None:
                return
            paper.status = PaperStatus.analyzing
            paper.updated_at = datetime.now(timezone.utc)
            await db.commit()

            analyze_agent = AnalyzeAgent(db)
            ana_task = await analyze_agent.create_task(
                "analyze",
                {"paper_id": paper_id, "stuck_recover": True},
                related_paper_id=paper_id,
            )
            await db.commit()
            out = await analyze_agent.execute(ana_task)
            score = float(out.get("relevance_score", 0.0))
            paper2 = await db.get(Paper, paper_id)
            if paper2:
                paper2.status = (
                    PaperStatus.pending_review if score >= 0.6 else PaperStatus.rejected
                )
                paper2.updated_at = datetime.now(timezone.utc)
                await db.commit()
            logger.info(
                "[analyze recover] 自动修复完成 paper_id=%s score=%.2f", paper_id, score
            )
    except Exception as e:
        logger.warning("[analyze recover] 重试分析失败 paper_id=%s: %s", paper_id, e)
        async with AsyncSessionLocal() as db2:
            paper2 = await db2.get(Paper, paper_id)
            if paper2:
                paper2.status = PaperStatus.rejected
                paper2.updated_at = datetime.now(timezone.utc)
                await db2.commit()


# 各任务类型的超时门槛（分钟）：依任务正常时长设；超时后任务被强制标记 failed
_TASK_TIMEOUT_MINUTES: dict[TaskType, int] = {
    TaskType.download: 10,
    TaskType.analyze: 5,
    TaskType.preprocess: 15,
    TaskType.vectorize: 15,
    TaskType.graph: 15,
    TaskType.search: 5,
}


async def _cleanup_stale_tasks() -> None:
    """所有 task 类型超时检查：任何 running 状态、started_at 超过其类型阈值的任务都被标记 failed。"""
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        all_failed = 0
        for task_type, minutes in _TASK_TIMEOUT_MINUTES.items():
            cutoff = now - timedelta(minutes=minutes)
            result = await db.execute(
                select(AgentTask).where(
                    AgentTask.task_type == task_type,
                    AgentTask.status == TaskStatus.running,
                    AgentTask.started_at.is_not(None),
                    AgentTask.started_at < cutoff,
                )
            )
            stale = list(result.scalars().all())
            for t in stale:
                t.status = TaskStatus.failed
                t.error_message = (
                    f"{task_type.value} 任务运行超过 {minutes} 分钟，已被调度器自动终止"
                )
                t.finished_at = now
                all_failed += 1
        if all_failed:
            await db.commit()
            logger.warning("清理超时任务 %s 个（all types）", all_failed)

        # 保留清理：agent_tasks 只增不减会让上面这些每 tick 的扫描越来越慢。
        # 删掉 14 天前、已终态（success/failed）的历史任务；进行中的绝不动。
        retain_cutoff = now - timedelta(days=14)
        del_res = await db.execute(
            delete(AgentTask).where(
                AgentTask.status.in_((TaskStatus.success, TaskStatus.failed)),
                AgentTask.created_at < retain_cutoff,
            )
        )
        deleted = del_res.rowcount or 0
        if deleted:
            await db.commit()
            logger.info("保留清理：删除 %s 条 14 天前的终态任务", deleted)


def start_scheduler() -> asyncio.Task:
    """启动每分钟检查一次的队列任务（非阻塞）。"""
    global _task
    if _task is not None and not _task.done():
        return _task
    _task = asyncio.create_task(_scheduler_loop(), name="studymate_scheduler")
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
