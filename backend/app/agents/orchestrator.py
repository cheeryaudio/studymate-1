# Orchestrator：检索→多篇并行（下载→分析）流水线，以及向量化与队列扫描。
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.analyze_agent import AnalyzeAgent
from app.agents.download_agent import DownloadAgent
from app.agents.preprocess_agent import PreprocessAgent
from app.agents.search_agent import SearchAgent
from app.agents.vectorize_agent import VectorizeAgent
from app.database import AsyncSessionLocal
from app.models.paper import Paper, PaperSource, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.rag.paper_identity import (
    expanded_search_limit,
    filter_new_paper_metas,
    find_existing_paper,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)


def _paper_from_meta(meta: dict[str, Any]) -> Paper:
    src_raw = str(meta.get("source") or "arxiv").lower()
    if src_raw in ("semantic_scholar", "semanticscholar"):
        ps = PaperSource.semanticscholar
    elif src_raw == "pubmed":
        ps = PaperSource.pubmed
    else:
        ps = PaperSource.arxiv
    authors = meta.get("authors") or []
    if not isinstance(authors, list):
        authors = []
    return Paper(
        id=str(uuid.uuid4()),
        title=str(meta.get("title") or ""),
        authors=json.dumps(authors, ensure_ascii=False),
        abstract=str(meta.get("abstract") or ""),
        doi=meta.get("doi"),
        arxiv_id=meta.get("arxiv_id"),
        url=meta.get("url"),
        source=ps,
        status=PaperStatus.found,
    )


class Orchestrator:
    """多 Agent 调度器（非 BaseAgent 子类）。"""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _log(self, msg: str) -> None:
        logger.info("[orchestrator] %s", msg)


    @staticmethod
    async def _run_paper_pipeline(db: AsyncSession, meta: dict[str, Any]) -> dict[str, Any]:
        """单篇：建 Paper → download → analyze → 按分数 pending_review / rejected。独立 session 内执行。"""
        existing = await find_existing_paper(db, meta)
        if existing is not None:
            return {
                "paper_id": existing.id,
                "outcome": "skipped_existing",
                "title": existing.title,
            }
        paper = _paper_from_meta(meta)
        db.add(paper)
        await db.flush()
        pid = paper.id

        da = DownloadAgent(db)
        d_task = await da.create_task(
            "download",
            {
                "paper_id": pid,
                "arxiv_id": paper.arxiv_id,
                "url": paper.url,
                "doi": paper.doi,
                "source": paper.source.value if paper.source else str(meta.get("source") or "arxiv"),
            },
            related_paper_id=pid,
        )
        try:
            await da.execute(d_task)
        except Exception as e:
            logger.warning("[orchestrator] download failed %s: %s", pid, e)
            rp = await db.get(Paper, pid)
            if rp:
                rp.status = PaperStatus.rejected
                await db.commit()
            return {"paper_id": pid, "outcome": "rejected_download", "error": str(e)}

        rp = await db.get(Paper, pid)
        if rp:
            rp.status = PaperStatus.analyzing
            await db.commit()

        aa = AnalyzeAgent(db)
        a_task = await aa.create_task("analyze", {"paper_id": pid}, related_paper_id=pid)
        try:
            out = await aa.execute(a_task)
        except Exception as e:
            logger.warning("[orchestrator] analyze failed %s: %s", pid, e)
            rp2 = await db.get(Paper, pid)
            if rp2:
                rp2.status = PaperStatus.rejected
                await db.commit()
            return {"paper_id": pid, "outcome": "rejected_analyze", "error": str(e)}

        score = float(out.get("relevance_score", 0.0))
        rp3 = await db.get(Paper, pid)
        if rp3:
            if score >= 0.6:
                rp3.status = PaperStatus.pending_review
                outcome = "pending_review"
            else:
                rp3.status = PaperStatus.rejected
                outcome = "rejected"
            await db.commit()
        else:
            outcome = "unknown"

        return {"paper_id": pid, "outcome": outcome, "score": score}

    async def dispatch_search(
        self,
        query: str,
        sources: list[str],
        max_results: int = 10,
        *,
        api_task_id: str | None = None,
    ) -> dict[str, Any]:
        """
        检索并并行跑每篇文献的下载+分析流水线。
        api_task_id 若提供，则同步更新该 AgentTask 的最终状态与 output。
        """
        now = datetime.now(timezone.utc)
        if api_task_id:
            parent = await self.db.get(AgentTask, api_task_id)
            if parent is None:
                raise ValueError("search task 不存在")
            parent.status = TaskStatus.running
            parent.started_at = now
            parent.error_message = None
            await self.db.commit()

        stats: dict[str, Any] = {
            "found": 0,
            "downloaded": 0,
            "pending_review": 0,
            "rejected": 0,
            "failed": 0,
        }

        try:
            sa = SearchAgent(self.db)
            payload = {
                "query": query,
                "sources": sources,
                "max_results": expanded_search_limit(max_results),
            }
            st = await sa.create_task("search", payload, None)
            search_out = await sa.execute(st)
            raw_papers: list[dict[str, Any]] = list(search_out.get("papers") or [])
            papers, skipped_existing = await filter_new_paper_metas(
                self.db,
                raw_papers,
                limit=max_results,
            )

            # 相关性 gate：阻止 Orchestrator 全自动流水线把跑题论文一路下载到分析阶段
            try:
                from app.agents.memory_store import get_research_focus
                from app.api.chat import _filter_papers_by_relevance
                from app.config import get_settings as _gs

                settings = _gs()
                if settings.CHAT_SEARCH_RELEVANCE_GATE and papers:
                    focus = await get_research_focus(self.db)
                    kept, rejected = await _filter_papers_by_relevance(
                        query,
                        papers,
                        settings.CHAT_SEARCH_RELEVANCE_THRESHOLD,
                        research_focus=focus,
                    )
                    if rejected:
                        logger.info(
                            "[orchestrator] relevance gate dropped %s/%s: %s",
                            len(rejected), len(papers),
                            [(r["title"][:60], r["score"]) for r in rejected],
                        )
                        stats["rejected_by_relevance"] = len(rejected)
                    papers = kept
            except Exception as e:
                logger.warning("[orchestrator] relevance gate failed (continuing): %s", e)
            source_counts: dict[str, int] = {}
            for p in papers:
                src = str(p.get("source") or "unknown")
                source_counts[src] = source_counts.get(src, 0) + 1
            stats["source_counts"] = source_counts
            stats["found"] = len(papers)
            stats["skipped_existing"] = len(skipped_existing)

            sem = asyncio.Semaphore(8)

            async def _bounded(meta: dict[str, Any]) -> dict[str, Any]:
                async with sem:
                    async with AsyncSessionLocal() as s2:
                        return await Orchestrator._run_paper_pipeline(s2, meta)

            results = await asyncio.gather(
                *[_bounded(p) for p in papers],
                return_exceptions=True,
            )

            stats["downloaded"] = sum(
                1
                for r in results
                if isinstance(r, dict)
                and r.get("outcome")
                not in ("rejected_download", "rejected_analyze", "skipped_existing")
            )
            stats["skipped_existing"] = int(stats.get("skipped_existing") or 0) + sum(
                1
                for r in results
                if isinstance(r, dict) and r.get("outcome") == "skipped_existing"
            )
            stats["pending_review"] = sum(
                1 for r in results if isinstance(r, dict) and r.get("outcome") == "pending_review"
            )
            stats["rejected"] = sum(
                1
                for r in results
                if isinstance(r, dict)
                and r.get("outcome")
                in ("rejected", "rejected_download", "rejected_analyze")
            )
            stats["failed"] = sum(1 for r in results if isinstance(r, Exception))

            if api_task_id:
                p2 = await self.db.get(AgentTask, api_task_id)
                if p2:
                    p2.status = TaskStatus.success
                    p2.output_data = {**search_out, "papers": papers, **stats}
                    p2.finished_at = datetime.now(timezone.utc)
                    await self.db.commit()

            return stats
        except Exception as e:
            if api_task_id:
                p2 = await self.db.get(AgentTask, api_task_id)
                if p2:
                    p2.status = TaskStatus.failed
                    p2.error_message = str(e)
                    p2.finished_at = datetime.now(timezone.utc)
                    await self.db.commit()
            raise

    async def dispatch_vectorize(
        self,
        paper_id: str,
        *,
        api_task_id: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        t_api: AgentTask | None = None
        if api_task_id:
            t_api = await self.db.get(AgentTask, api_task_id)
            if t_api:
                t_api.status = TaskStatus.running
                t_api.started_at = now
                t_api.error_message = None
                await self.db.commit()

        r = await self.db.execute(select(Paper).where(Paper.id == paper_id))
        paper = r.scalar_one_or_none()
        if paper is None:
            msg = f"Paper 不存在: {paper_id}"
            if t_api:
                t_api.status = TaskStatus.failed
                t_api.error_message = msg
                t_api.finished_at = datetime.now(timezone.utc)
                await self.db.commit()
            raise ValueError(msg)

        if paper.status not in (
            PaperStatus.preprocessing,
            PaperStatus.pending_vectorize,
        ):
            msg = f"Paper 状态不允许向量化: {paper.status}"
            if t_api:
                t_api.status = TaskStatus.failed
                t_api.error_message = msg
                t_api.finished_at = datetime.now(timezone.utc)
                await self.db.commit()
            raise ValueError(msg)

        try:
            if paper.status == PaperStatus.preprocessing:
                pre = PreprocessAgent(self.db)
                await pre.run({"paper_id": paper_id})
                await self.db.refresh(paper)

            vec = VectorizeAgent(self.db)
            out = await vec.run({"paper_id": paper_id})

            if t_api:
                t2 = await self.db.get(AgentTask, api_task_id)
                if t2:
                    t2.status = TaskStatus.success
                    t2.output_data = out
                    t2.finished_at = datetime.now(timezone.utc)
                    await self.db.commit()
            return {**out, "paper_id": paper_id}
        except Exception as e:
            if t_api:
                t2 = await self.db.get(AgentTask, api_task_id)
                if t2:
                    t2.status = TaskStatus.failed
                    t2.error_message = str(e)
                    t2.finished_at = datetime.now(timezone.utc)
                    await self.db.commit()
            raise

    async def process_pending_queue(self) -> dict[str, int]:
        """扫描 pending_vectorize 的文献，最多并发 3 路向量化。"""
        r = await self.db.execute(
            select(Paper.id).where(Paper.status == PaperStatus.pending_vectorize)
        )
        ids = [row[0] for row in r.all()]
        sem = asyncio.Semaphore(3)

        async def _one(pid: str) -> str:
            async with sem:
                try:
                    async with AsyncSessionLocal() as s2:
                        orch = Orchestrator(s2)
                        await orch.dispatch_vectorize(pid)
                    return "ok"
                except Exception as e:
                    logger.warning("process_pending_queue fail %s: %s", pid, e)
                    return "fail"

        flags = await asyncio.gather(*[_one(i) for i in ids], return_exceptions=True)
        processed = sum(1 for f in flags if f == "ok")
        failed = sum(1 for f in flags if f != "ok")
        return {"processed": processed, "failed": failed}
