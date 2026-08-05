# Agent tool implementations grouped by domain.
from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.agents.search_agent import SearchAgent
from app.agents.tool_runtime import AgentContext, ToolResult
from app.agents.tool_support import _find_paper, _fire_and_forget
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.queue import (
    enqueue_download,
    enqueue_preprocess_vectorize,
)
from app.rag.paper_identity import expanded_search_limit
from app.services.downloads import queue_download_task
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


async def _tool_search_external(ctx: AgentContext, args: dict) -> ToolResult:
    import asyncio as _asyncio

    from app.agents.download_agent import assess_download_risk, check_oa_status
    from app.agents.memory_store import get_research_focus
    from app.config import get_settings as _gs
    from app.rag.paper_identity import identity_keys
    from app.services.candidates import (
        batch_out,
        create_candidate_batch,
        filter_papers_by_relevance,
        parse_search_request,
    )

    # 长期研究方向：进 query 构造 + relevance 过滤两道闸门
    research_focus = ""
    try:
        research_focus = await get_research_focus(ctx.session)
    except Exception as e:
        logger.warning("read research focus failed: %s", e)

    query = (args.get("query") or "").strip()
    if query:
        parsed_query = query
        parsed_max = max(1, min(20, int(args.get("max_results") or 5)))
    else:
        parsed_query, parsed_max = await parse_search_request(
            ctx.user_message, ctx.literature_sources, research_focus=research_focus
        )

    settings = _gs()
    search_agent = SearchAgent(ctx.session)
    oa_sem = _asyncio.Semaphore(8)

    async def _annotate_oa(meta: dict) -> dict[str, Any]:
        # OpenAlex 在搜索阶段已带回确定的 OA 信号（open + 直链，或 closed）——
        # 直接复用，省去一次 Unpaywall 往返；仅当缺失/unknown 时才回查 Unpaywall。
        pre_status = meta.get("oa_status")
        if pre_status in ("open", "closed") and (
            pre_status == "closed" or meta.get("oa_url")
        ):
            info = {
                "oa_status": pre_status,
                "oa_url": meta.get("oa_url"),
                "host_type": meta.get("oa_host_type"),
                "license": None,
            }
        else:
            async with oa_sem:
                info = await check_oa_status(
                    doi=meta.get("doi"),
                    arxiv_id=meta.get("arxiv_id"),
                    timeout=8.0,
                )
        risk = assess_download_risk(
            oa_status=info["oa_status"],
            arxiv_id=meta.get("arxiv_id"),
            oa_url=info["oa_url"],
            paper_url=meta.get("url"),
            host_type=info["host_type"],
        )
        meta["oa_status"] = info["oa_status"]
        meta["oa_url"] = info["oa_url"]
        meta["oa_host_type"] = info["host_type"]
        meta["download_risk"] = risk
        return {
            "title": (meta.get("title") or "")[:80],
            "doi": meta.get("doi"),
            "arxiv_id": meta.get("arxiv_id"),
            "oa_status": info["oa_status"],
            "host_type": info["host_type"],
            "download_risk": risk,
        }

    async def _run_round(
        round_query: str, raw_limit: int
    ) -> tuple[list[dict], list[dict], list[dict]]:
        """跑一轮：search → relevance gate → OA pre-check。返回 (papers_with_oa, oa_summaries, relevance_rejected)。"""
        task = await search_agent.create_task(
            "search",
            {
                "query": round_query,
                "sources": ctx.literature_sources,
                "max_results": raw_limit,
                "confirm_before_download": True,
            },
            None,
        )
        out = await search_agent.execute(task)
        round_papers = list(out.get("papers") or [])

        rejected_local: list[dict] = []
        if settings.CHAT_SEARCH_RELEVANCE_GATE and round_papers:
            kept, rejected = await filter_papers_by_relevance(
                ctx.user_message or round_query,
                round_papers,
                settings.CHAT_SEARCH_RELEVANCE_THRESHOLD,
                research_focus=research_focus,
            )
            if rejected:
                logger.info(
                    "[search_external] relevance gate: kept %d/%d, dropped %s",
                    len(kept),
                    len(round_papers),
                    [(r["title"][:60], r["score"]) for r in rejected],
                )
                rejected_local = rejected
            round_papers = kept

        oa_summaries_local: list[dict] = []
        if round_papers:
            try:
                oa_summaries_local = await _asyncio.gather(
                    *[_annotate_oa(p) for p in round_papers]
                )
            except Exception as e:
                logger.warning("OA pre-check failed (non-fatal): %s", e)
        return round_papers, oa_summaries_local, rejected_local

    # ===== Round 1 =====
    r1_papers, oa_summaries, rejected_summaries = await _run_round(
        parsed_query, expanded_search_limit(parsed_max)
    )

    # T2: downloadability gate —— 进 batch 前按 download_risk 硬筛 + 排序。
    # high/blocked 进 dropped_undownloadable，不进 candidate batch，但保留题录给 agent，
    # 这样 agent 可以告诉用户「另外 X 篇是反爬/闭源，建议用 find_alternative_source 找 arXiv 替代」。
    # identity_keys 做轮间去重，避免 round-2 的同一篇重复入选。
    seen_keys: set[str] = set()

    def _take(meta: dict) -> bool:
        keys = identity_keys(meta) or {f"id:{id(meta)}"}
        if keys & seen_keys:
            return False
        seen_keys.update(keys)
        return True

    downloadable: list[dict] = []
    undownloadable: list[dict] = []
    for p in r1_papers:
        if not _take(p):
            continue
        risk = p.get("download_risk")
        (downloadable if risk in ("low", "medium") else undownloadable).append(p)

    # B: 顶不到 parsed_max 时再跑一轮加宽搜索补齐。
    # 关键约束：topup_limit 必须 **严格大于** r1_raw_limit，否则同一 query 重跑
    # 拿回的是同一批论文，dedup 后零新增——空跑一轮 LLM 评分。
    # 大小按 round1 已有 + 缺口估算，避免一次评 60 篇。
    topped_up = False
    r1_raw_limit = expanded_search_limit(parsed_max)
    deficit = parsed_max - len(downloadable)
    if deficit > 0:
        topup_limit = min(50, r1_raw_limit + max(deficit * 4, 10))
        if topup_limit > r1_raw_limit:
            logger.info(
                "[search_external] top-up: round1 gave %d downloadable, target %d (deficit %d) → search %d more",
                len(downloadable),
                parsed_max,
                deficit,
                topup_limit,
            )
            r2_papers, oa2, rej2 = await _run_round(parsed_query, topup_limit)
            oa_summaries = oa_summaries + oa2
            rejected_summaries = rejected_summaries + rej2
            for p in r2_papers:
                if not _take(p):
                    continue
                risk = p.get("download_risk")
                (downloadable if risk in ("low", "medium") else undownloadable).append(
                    p
                )
            topped_up = True

    # 排序：low 优先于 medium（保持相关度顺序内的相对位置）
    downloadable.sort(key=lambda p: 0 if p.get("download_risk") == "low" else 1)
    selected = downloadable[:parsed_max]
    overflow_downloadable = len(downloadable) - len(selected)

    dropped_undownloadable = [
        {
            "title": (p.get("title") or "")[:80],
            "doi": p.get("doi"),
            "arxiv_id": p.get("arxiv_id"),
            "download_risk": p.get("download_risk"),
            "oa_status": p.get("oa_status"),
        }
        for p in undownloadable
    ]

    # 统计按整体（含 dropped）算，让 agent 看到全貌
    oa_open_count = sum(1 for s in oa_summaries if s.get("oa_status") == "open")
    oa_closed_count = sum(1 for s in oa_summaries if s.get("oa_status") == "closed")
    oa_unknown_count = sum(1 for s in oa_summaries if s.get("oa_status") == "unknown")
    risk_low = sum(1 for s in oa_summaries if s.get("download_risk") == "low")
    risk_medium = sum(1 for s in oa_summaries if s.get("download_risk") == "medium")
    risk_high = sum(1 for s in oa_summaries if s.get("download_risk") == "high")
    risk_blocked = sum(1 for s in oa_summaries if s.get("download_risk") == "blocked")

    batch = await create_candidate_batch(
        ctx.session,
        ctx.conversation_id,
        ctx.assistant_message_id,
        parsed_query,
        selected,
        limit=parsed_max,
    )

    batch_out = await batch_out(ctx.session, batch)
    n = len(batch_out.candidates)
    sse = [
        {
            "type": "paper_candidates",
            "content": batch_out.model_dump(mode="json"),
        }
    ]
    parts = []
    if n:
        pool_total = len(downloadable) + len(undownloadable)
        parts.append(
            f"外网检索完成，已为你筛出 {n} 篇大概率能下载的候选"
            f"（目标 {parsed_max} 篇，可下载池 {len(downloadable)}/{pool_total}）。"
        )
        if topped_up:
            parts.append("（第一轮不够，触发了一次加宽兜底搜索）")
        if len(undownloadable) > 0:
            parts.append(
                f"⚠ 另有 {len(undownloadable)} 篇被「不可下载闸」剔除（出版方反爬 / 闭源）——已**不进**候选列表，"
                "题录在 dropped_undownloadable 字段。需要的话用 find_alternative_source 找 arXiv preprint 替代。"
            )
        if n < parsed_max:
            parts.append(
                f"⚠ 实际只凑出 {n} 篇可下载候选（用户期望 {parsed_max}）。"
                "可以换 query 重试，或主动告知用户允许 high-risk 出版方候选（目前默认严筛）。"
            )
        parts.append(
            "准备好后用 confirm_pending_downloads 排队，并务必跟进 wait_for_paper_pipeline。"
        )
    else:
        if undownloadable:
            parts.append(
                f"外网检索完成：搜到 {len(undownloadable)} 篇相关论文但全部被「不可下载闸」剔除（出版方反爬 / 闭源）。"
                "建议换关键词或用 find_alternative_source 找 arXiv preprint 版本。"
            )
        else:
            parts.append(
                "外网检索完成，但搜到的结果与库内重复或全部被相关性过滤剔除，未生成新的下载候选。"
            )
    if rejected_summaries:
        parts.append(
            f"（已剔除 {len(rejected_summaries)} 篇与研究方向不符的结果，最低分例："
            + ", ".join(
                f"{r['title'][:30]}({r['score']:.1f})" for r in rejected_summaries[:3]
            )
            + "）"
        )
    summary = " ".join(parts)
    return ToolResult(
        True,
        summary,
        {
            "batch_id": batch.id,
            "count": n,
            "target": parsed_max,
            "query": parsed_query,
            "rejected": rejected_summaries,
            "research_focus_used": bool(research_focus.strip()),
            "topped_up": topped_up,
            # T1: 给 agent 看 per-paper OA 状态，决定要不要劝退 / 找替代
            "oa_summary": {
                "open": oa_open_count,
                "closed": oa_closed_count,
                "unknown": oa_unknown_count,
            },
            "risk_summary": {
                "low": risk_low,
                "medium": risk_medium,
                "high": risk_high,
                "blocked": risk_blocked,
            },
            "papers_oa": oa_summaries,
            # T2: 被「不可下载闸」剔除的论文，不进 batch 但留题录给 agent
            "dropped_undownloadable": dropped_undownloadable,
            # 通过下载性但超出 N 的，给 agent 知道还有备选
            "overflow_downloadable": overflow_downloadable,
        },
        sse_events=sse,
    )


async def _tool_confirm_downloads(ctx: AgentContext) -> ToolResult:
    from app.services.candidates import (
        latest_pending_batch,
        queue_candidate_downloads,
    )

    batch = await latest_pending_batch(ctx.session, ctx.conversation_id)
    if batch is None:
        return ToolResult(False, "当前会话没有待确认的下载候选批次。", {})
    n = await queue_candidate_downloads(ctx.session, batch, ctx.background_tasks)
    return ToolResult(
        True, f"已为 {n} 篇候选创建下载任务，可在任务动态查看进度。", {"queued": n}
    )


async def _tool_queue_download(ctx: AgentContext, args: dict) -> ToolResult:
    paper = await _find_paper(ctx.session, str(args.get("paper_id", "")))
    if paper is None:
        return ToolResult(False, "文献不存在。", {})
    task_id = await queue_download_task(ctx.session, paper)
    await ctx.session.commit()
    await enqueue_download(task_id)
    return ToolResult(
        True,
        f"已创建下载任务 task_id={task_id}，文献《{paper.title or paper.id}》。",
        {"task_id": task_id, "paper_id": paper.id},
    )


async def _tool_ingest(ctx: AgentContext, args: dict) -> ToolResult:
    paper = await _find_paper(ctx.session, str(args.get("paper_id", "")))
    if paper is None:
        return ToolResult(False, "文献不存在。", {})
    if not (paper.local_path or "").strip():
        return ToolResult(False, "文献尚无 PDF，请先下载。", {})
    paper.status = PaperStatus.preprocessing
    paper.updated_at = datetime.now(UTC)
    await ctx.session.commit()
    await enqueue_preprocess_vectorize(paper.id)
    return ToolResult(
        True,
        f"已开始预处理+向量化：《{paper.title or paper.id}》，完成后状态为 vectorized。",
        {"paper_id": paper.id},
    )


async def _tool_run_search_pipeline(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.tasks import _background_search

    query = (args.get("query") or "").strip()
    max_results = max(1, min(20, int(args.get("max_results") or 5)))
    if not query:
        return ToolResult(False, "需要 query 参数。", {})
    task_id = str(uuid.uuid4())
    ctx.session.add(
        AgentTask(
            id=task_id,
            task_type=TaskType.search,
            status=TaskStatus.pending,
            input_data={
                "query": query,
                "sources": ctx.literature_sources,
                "max_results": max_results,
            },
        )
    )
    await ctx.session.commit()
    _fire_and_forget(_background_search(task_id), label="_background_search")
    return ToolResult(
        True,
        f"已启动外网检索+下载分析流水线 task_id={task_id}，query={query}。",
        {"task_id": task_id},
    )


async def _tool_get_paper_tasks(ctx: AgentContext, args: dict) -> ToolResult:
    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    limit = max(1, min(int(args.get("limit") or 20), 50))
    stmt = (
        select(AgentTask)
        .where(AgentTask.related_paper_id == pid)
        .order_by(AgentTask.created_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    tasks = list(rs.scalars().all())
    items = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "status": t.status.value,
            "error_message": t.error_message,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        }
        for t in tasks
    ]
    return ToolResult(
        True,
        f"paper_id={pid} 关联 {len(items)} 条任务（最近 {limit}）。",
        {"paper_id": pid, "tasks": items},
    )


async def _tool_wait_for_paper_pipeline(ctx: AgentContext, args: dict) -> ToolResult:
    """轮询某篇论文的最新任务（下载/分析/预处理/向量化）直到稳定。

    "稳定" = 该篇没有任何 running/pending 任务，且 paper.status 不再处于 *ing 中间态
    （downloading/analyzing/preprocessing）。返回最近 N 条任务记录，含 error_message。
    """
    import asyncio as _asyncio
    from datetime import datetime as _dt

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    try:
        # 默认 60s（之前 30s 在多篇 + Akamai 兜底场景下经常不够）；最大 180s
        timeout = max(1, min(int(args.get("timeout_seconds") or 60), 180))
    except (TypeError, ValueError):
        timeout = 60
    try:
        interval = max(1, min(int(args.get("poll_interval_seconds") or 3), 30))
    except (TypeError, ValueError):
        interval = 3

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})

    INTERMEDIATE = {
        PaperStatus.downloading,
        PaperStatus.analyzing,
        PaperStatus.preprocessing,
    }

    deadline = _dt.now(UTC).timestamp() + timeout
    last_status = paper.status
    polls = 0

    while True:
        await ctx.session.refresh(paper)
        last_status = paper.status

        rs = await ctx.session.execute(
            select(AgentTask)
            .where(AgentTask.related_paper_id == pid)
            .order_by(AgentTask.created_at.desc())
            .limit(8)
        )
        tasks = list(rs.scalars().all())
        running = [
            t for t in tasks if t.status in (TaskStatus.running, TaskStatus.pending)
        ]

        stable = (paper.status not in INTERMEDIATE) and (not running)
        if stable or _dt.now(UTC).timestamp() >= deadline:
            break
        polls += 1
        await _asyncio.sleep(interval)

    rs = await ctx.session.execute(
        select(AgentTask)
        .where(AgentTask.related_paper_id == pid)
        .order_by(AgentTask.created_at.desc())
        .limit(8)
    )
    tasks = list(rs.scalars().all())
    task_items = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "status": t.status.value,
            "error_message": t.error_message,
            "output_data": t.output_data if isinstance(t.output_data, dict) else None,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        }
        for t in tasks
    ]
    failed = [t for t in task_items if t["status"] == "failed"]

    intermediate_now = last_status in INTERMEDIATE
    running_now = [t for t in task_items if t["status"] in ("running", "pending")]

    # T4: 失败时给 agent 明确的下一步建议
    recommended_action: str | None = None
    next_tool: str | None = None

    if intermediate_now or running_now:
        summary = (
            f"《{paper.title or pid}》仍在流水线中：status={last_status.value}；"
            f"{len(running_now)} 个任务进行中。等了 {polls * interval}s 还在跑。"
            "下载/向量化未结束**不是失败**——再调一次 wait_for_paper_pipeline(timeout_seconds=120) 等下去。"
        )
        # 仍在跑 ≠ 失败：返回 ok=True 但用 recommended_action 通知 agent 继续等
        ok = True
        recommended_action = "wait_more"
        next_tool = "wait_for_paper_pipeline"
    elif failed:
        latest = failed[0]
        err = (latest.get("error_message") or "").lower()
        out_data = latest.get("output_data") or {}
        bot = bool(out_data.get("bot_challenge"))
        already_exists = "库内已存在" in (latest.get("error_message") or "")

        # 分类建议
        if already_exists:
            recommended_action = "skip_duplicate"
            next_tool = None
            suggestion = "原因是库内已有同篇文献，直接告诉用户即可，无需重试。"
        elif bot or "出版方返回 html" in err or "akamai" in err or "403" in err:
            # bot challenge / publisher 拦截 → 找 arXiv 替代
            recommended_action = "find_alternative"
            next_tool = "find_alternative_source"
            suggestion = (
                f"判定为出版方反爬拦截（bot_challenge=True 或 403/HTML 响应）。"
                f"立刻调用 find_alternative_source(paper_id={pid}) 找 arXiv preprint，"
                f"找到后用 replace_paper_url_and_retry 切换并重试。"
                f"若 arXiv 没收录，向用户解释并提供 article_url 让其手动下载。"
            )
        elif paper.arxiv_id:
            # arXiv 自己失败 → 罕见，可能 paper 被撤回 / id 错
            recommended_action = "report_to_user"
            next_tool = None
            suggestion = (
                "arXiv 直链失败（罕见情况）。可能 paper 被撤回或 arxiv_id 有误，"
                "建议告知用户、必要时核对 arxiv_id。"
            )
        elif paper.doi:
            # 非 bot 失败但有 DOI → 仍可试 arXiv 替代
            recommended_action = "find_alternative"
            next_tool = "find_alternative_source"
            suggestion = (
                f"下载失败但论文有 DOI。可尝试 find_alternative_source(paper_id={pid}) "
                f"看 arXiv 是否有 preprint 版本；找不到则告知用户失败原因。"
            )
        else:
            recommended_action = "report_to_user"
            next_tool = None
            suggestion = (
                "无 DOI / arxiv_id，且非 bot 拦截。可能是 URL 失效或网络问题，"
                "告知用户并附上原 article_url。"
            )

        article_url = out_data.get("article_url")
        summary = (
            f"《{paper.title or pid}》流水线**失败**：最后失败的任务是 {latest['task_type']}，"
            f"原因：{latest['error_message']}。当前 status={last_status.value}。\n"
            f"➜ 建议：{suggestion}"
            + (f" 原文章页：{article_url}" if article_url else "")
        )
        ok = False
    else:
        summary = (
            f"《{paper.title or pid}》流水线稳定。status={last_status.value}，"
            f"最近 {len(task_items)} 条任务均结束"
        )
        ok = last_status not in (PaperStatus.rejected,)

    return ToolResult(
        ok,
        summary,
        {
            "paper_id": pid,
            "title": paper.title,
            "current_status": last_status.value,
            "polls": polls,
            "waited_seconds": polls * interval,
            "timed_out": intermediate_now or bool(running_now),
            "tasks": task_items,
            "failed_tasks": failed,
            # T4: 明确告诉 agent 下一步该做什么
            "recommended_action": recommended_action,
            "next_tool": next_tool,
        },
    )


def _normalize_title_tokens(t: str) -> set[str]:
    """简单分词：小写、移非字母数字、去单字符和常见停用词。"""
    if not t:
        return set()
    s = re.sub(r"[^A-Za-z0-9]+", " ", t.lower())
    stop = {
        "a",
        "an",
        "the",
        "of",
        "and",
        "or",
        "in",
        "on",
        "for",
        "to",
        "with",
        "by",
        "from",
        "at",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "this",
        "that",
        "these",
        "those",
        "we",
        "i",
        "our",
        "you",
        "they",
        "he",
        "she",
        "it",
        "its",
        "as",
        "but",
        "not",
        "no",
        "via",
        "using",
        "based",
        "through",
        "study",
        "studies",
        "analysis",
        "review",
    }
    return {w for w in s.split() if len(w) > 2 and w not in stop}


def _title_similarity(a: str, b: str) -> float:
    """Jaccard token similarity 0~1。"""
    ta, tb = _normalize_title_tokens(a), _normalize_title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


async def _search_arxiv_for_alternative(
    title: str,
    first_authors: list[str],
    *,
    max_results: int = 8,
) -> list[dict[str, Any]]:
    """用标题 + 第一作者搜 arXiv，返回原始结果（含 arxiv_id / title / authors）。"""
    import xml.etree.ElementTree as ET
    from urllib.parse import quote as _q

    import httpx

    # 构造较精确的查询：title 全词 + au 限定 第一作者
    q_parts = []
    norm_title = re.sub(r"[^A-Za-z0-9 ]+", " ", title or "").strip()
    if norm_title:
        # arXiv api 用空格分词 + ti: 字段
        ti = " AND ".join(f"ti:{w}" for w in norm_title.split() if len(w) > 2)[:600]
        if ti:
            q_parts.append(f"({ti})")
    if first_authors:
        a = first_authors[0]
        last = a.split()[-1] if a else ""
        if last:
            q_parts.append(f"au:{last}")
    if not q_parts:
        return []
    q = " AND ".join(q_parts)
    url = (
        "http://export.arxiv.org/api/query"
        f"?search_query={_q(q)}&start=0&max_results={max_results}&sortBy=relevance"
    )

    out: list[dict[str, Any]] = []
    atom = "{http://www.w3.org/2005/Atom}"
    # arXiv 的 API 对高频请求会 429，要求约 3s/次。失败时退避重试一次
    root = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                r = await client.get(url)
                if r.status_code == 429:
                    await asyncio.sleep(4.0)
                    continue
                r.raise_for_status()
                root = ET.fromstring(r.text)
                break
        except Exception:
            if attempt == 0:
                await asyncio.sleep(2.0)
                continue
            return out
    if root is None:
        return out

    for entry in root.findall(f"{atom}entry"):
        te = entry.find(f"{atom}title")
        ie = entry.find(f"{atom}id")
        title_ = (te.text or "").strip().replace("\n", " ") if te is not None else ""
        raw_id = (ie.text or "").strip() if ie is not None else ""
        m = re.search(r"arxiv\.org/abs/([^/]+)", raw_id)
        arxiv_id = m.group(1) if m else raw_id.rsplit("/", 1)[-1]
        # 去掉版本号尾巴 vN
        clean_id = re.sub(r"v\d+$", "", arxiv_id) if arxiv_id else None
        authors_ = []
        for a in entry.findall(f"{atom}author"):
            ne = a.find(f"{atom}name")
            if ne is not None and ne.text:
                authors_.append(ne.text.strip())
        out.append(
            {
                "arxiv_id": clean_id,
                "title": title_,
                "authors": authors_,
            }
        )
    return out


async def _tool_find_alternative_source(ctx: AgentContext, args: dict) -> ToolResult:
    """给一个 paper_id，找它在 arXiv 上的可下载 preprint 版本。"""
    from app.models.paper import Paper as _Paper

    paper_id = str(args.get("paper_id") or "").strip()
    if not paper_id:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})

    paper = await ctx.session.get(_Paper, paper_id)
    if paper is None:
        return ToolResult(
            False, f"未找到 paper_id={paper_id}。", {"error": "not_found"}
        )

    if paper.arxiv_id:
        return ToolResult(
            True,
            f"该论文本身已经是 arXiv 来源 (arxiv_id={paper.arxiv_id})，不需要找替代源。",
            {"already_arxiv": True, "arxiv_id": paper.arxiv_id},
        )

    title = (paper.title or "").strip()
    if not title:
        return ToolResult(
            False,
            "该 paper 没有标题，无法在 arXiv 搜索匹配。",
            {"error": "no_title"},
        )

    # authors 字段在 DB 里通常存 JSON 字符串或逗号串
    raw_authors = paper.authors or ""
    try:
        import json as _json

        parsed = _json.loads(raw_authors) if raw_authors.startswith("[") else None
    except Exception:
        parsed = None
    if isinstance(parsed, list):
        first_authors = [str(a) for a in parsed[:3]]
    else:
        first_authors = [s.strip() for s in str(raw_authors).split(",") if s.strip()][
            :3
        ]

    results = await _search_arxiv_for_alternative(title, first_authors, max_results=8)
    if not results:
        return ToolResult(
            True,
            f"arXiv 没搜到与《{title[:60]}》匹配的 preprint。可能这篇没上 arXiv，建议告知用户手动下载。",
            {"found": False, "candidates": []},
        )

    # 计算相似度并排序
    scored: list[dict[str, Any]] = []
    for r in results:
        if not r.get("arxiv_id"):
            continue
        sim = _title_similarity(title, r.get("title") or "")
        scored.append({**r, "similarity": round(sim, 3)})
    scored.sort(key=lambda x: x["similarity"], reverse=True)

    best = scored[0] if scored else None
    if not best:
        return ToolResult(
            True,
            "arXiv 搜到结果但没有可用 arxiv_id。",
            {"found": False, "candidates": []},
        )

    THRESHOLD_STRONG = 0.6
    THRESHOLD_WEAK = 0.35
    if best["similarity"] >= THRESHOLD_STRONG:
        msg = (
            f"✓ 找到强匹配：《{best['title'][:80]}》arxiv_id={best['arxiv_id']} "
            f"相似度 {best['similarity']:.2f}。"
            f"可直接调 replace_paper_url_and_retry(paper_id={paper_id}, new_arxiv_id={best['arxiv_id']})。"
        )
        confidence = "strong"
    elif best["similarity"] >= THRESHOLD_WEAK:
        msg = (
            f"找到弱匹配：《{best['title'][:80]}》arxiv_id={best['arxiv_id']} "
            f"相似度 {best['similarity']:.2f}。"
            f"建议先跟用户确认是不是同一篇再 replace_paper_url_and_retry。"
        )
        confidence = "weak"
    else:
        msg = (
            f"没找到足够相似的 arXiv preprint（最高分 {best['similarity']:.2f}<{THRESHOLD_WEAK}）。"
            "建议提示用户手动下载。"
        )
        confidence = "none"

    return ToolResult(
        True,
        msg,
        {
            "paper_id": paper_id,
            "original_title": title,
            "best_match": best,
            "all_candidates": scored[:5],
            "confidence": confidence,
        },
    )


async def _tool_replace_paper_url_and_retry(
    ctx: AgentContext, args: dict
) -> ToolResult:
    """把 paper 的 arxiv_id / url 换成新值，重置状态，重排下载。"""
    from app.models.paper import Paper as _Paper
    from app.models.paper import PaperSource, PaperStatus
    from app.services.downloads import queue_download_task

    paper_id = str(args.get("paper_id") or "").strip()
    new_arxiv_id = (
        (args.get("new_arxiv_id") or "").strip() if args.get("new_arxiv_id") else None
    )
    new_url = (args.get("new_url") or "").strip() if args.get("new_url") else None
    if not paper_id:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    if not new_arxiv_id and not new_url:
        return ToolResult(
            False,
            "需要 new_arxiv_id 或 new_url 至少一个。",
            {"error": "missing_target"},
        )

    paper = await ctx.session.get(_Paper, paper_id)
    if paper is None:
        return ToolResult(
            False, f"未找到 paper_id={paper_id}。", {"error": "not_found"}
        )

    if new_arxiv_id:
        # arxiv_id 形如 2401.04088 或 cs/0703109 —— 去掉可能的 .pdf / vN 尾巴
        aid = re.sub(r"\.pdf$", "", new_arxiv_id, flags=re.I)
        aid = re.sub(r"v\d+$", "", aid)
        paper.arxiv_id = aid
        paper.url = f"https://arxiv.org/abs/{aid}"
        paper.source = PaperSource.arxiv
    if new_url:
        paper.url = new_url
        # 不动 source；保持原来的来源

    paper.status = PaperStatus.found
    paper.local_path = None
    paper.error_message = None
    await ctx.session.commit()

    # 重新排队
    try:
        task_id = await queue_download_task(ctx.session, paper)
    except Exception as e:
        return ToolResult(
            False,
            f"重排下载失败：{e}",
            {"error": "queue_failed", "paper_id": paper_id},
        )
    # queue_download_task 只 add 不 commit，必须显式 commit 否则后台 session 看不到
    await ctx.session.commit()
    await enqueue_download(task_id)

    desc = []
    if new_arxiv_id:
        desc.append(f"arxiv_id→{paper.arxiv_id}")
    if new_url:
        desc.append(f"url→{paper.url[:60]}")
    return ToolResult(
        True,
        f"已把 paper_id={paper_id} 切换到 {' / '.join(desc)} 并重排下载 task_id={task_id}。"
        "**必须**用 wait_for_paper_pipeline 确认实际结果。",
        {
            "paper_id": paper_id,
            "task_id": task_id,
            "new_arxiv_id": paper.arxiv_id,
            "new_url": paper.url,
        },
    )


async def _tool_import_paper_from_url(ctx: AgentContext, args: dict) -> ToolResult:
    """识别 arXiv / DOI 输入；查元数据；建 Paper 行；排队下载流水线。"""
    import re as _re
    import uuid as _uuid
    import xml.etree.ElementTree as ET

    import httpx

    from app.models.paper import PaperSource
    from app.rag.paper_identity import (
        find_existing_paper,
        find_existing_paper_any_status,
    )
    from app.services.downloads import queue_download_task

    raw_input = str(args.get("url_or_id") or "").strip()
    if not raw_input:
        return ToolResult(False, "缺少 url_or_id。", {"error": "missing_url_or_id"})

    # 1) 抽 arxiv_id
    arxiv_id: str | None = None
    doi: str | None = None
    m_abs = _re.search(
        r"arxiv\.org/abs/([0-9]{4}\.[0-9]{4,6}(?:v\d+)?|[a-z\-]+/\d+(?:v\d+)?)",
        raw_input,
        _re.I,
    )
    m_pdf = _re.search(
        r"arxiv\.org/pdf/([0-9]{4}\.[0-9]{4,6}(?:v\d+)?|[a-z\-]+/\d+(?:v\d+)?)(?:\.pdf)?",
        raw_input,
        _re.I,
    )
    m_id_only = _re.fullmatch(
        r"\s*([0-9]{4}\.[0-9]{4,6}(?:v\d+)?|[a-z\-]+/\d+(?:v\d+)?)\s*", raw_input, _re.I
    )
    if m_abs:
        arxiv_id = m_abs.group(1)
    elif m_pdf:
        arxiv_id = m_pdf.group(1)
    elif m_id_only:
        arxiv_id = m_id_only.group(1)

    # 2) DOI
    m_doi_url = _re.search(r"(?:doi\.org/|dx\.doi\.org/)(10\.[^\s]+)", raw_input, _re.I)
    m_doi_only = _re.fullmatch(r"\s*(10\.\S+/\S+)\s*", raw_input)
    if m_doi_url:
        doi = m_doi_url.group(1).rstrip("/")
    elif m_doi_only:
        doi = m_doi_only.group(1).rstrip("/")
    else:
        # Nature 文章 URL 的 article id 即 DOI 后半段，可拼回 10.1038/<article-id>
        m_nature = _re.search(
            r"nature\.com/articles/(s\d{5}-\d{3}-\d{5}-\d)", raw_input, _re.I
        )
        if m_nature:
            doi = f"10.1038/{m_nature.group(1)}"

    if not arxiv_id and not doi:
        return ToolResult(
            False,
            f"无法从「{raw_input[:80]}」识别 arxiv_id 或 DOI。"
            "支持：https://arxiv.org/abs/X、arxiv pdf 链接、纯 arxiv id、doi.org 链接、纯 doi。",
            {"error": "unrecognized_format"},
        )

    # 3) 查重
    existing = await find_existing_paper(
        ctx.session,
        {"doi": doi, "arxiv_id": arxiv_id, "title": None},
        exclude_paper_id=None,
    )
    if existing is not None:
        return ToolResult(
            True,
            f"该论文已在库内：《{existing.title or existing.id}》paper_id={existing.id} status={existing.status.value}",
            {
                "already_in_library": True,
                "paper_id": existing.id,
                "title": existing.title,
                "status": existing.status.value,
            },
        )

    # 4) 拉元数据
    title = ""
    abstract = ""
    authors: list[str] = []
    url_field = raw_input
    source_enum = PaperSource.arxiv if arxiv_id else PaperSource.manual

    if arxiv_id:
        try:
            atom = "{http://www.w3.org/2005/Atom}"
            api_url = f"http://export.arxiv.org/api/query?id_list={arxiv_id}"
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                r = await client.get(api_url)
                r.raise_for_status()
                root = ET.fromstring(r.text)
            entry = root.find(f"{atom}entry")
            if entry is None:
                raise RuntimeError("arxiv 未返回 entry")
            te = entry.find(f"{atom}title")
            se = entry.find(f"{atom}summary")
            title = (
                (te.text or "").strip().replace("\n", " ")
                if te is not None
                else arxiv_id
            )
            abstract = (
                (se.text or "").strip().replace("\n", " ") if se is not None else ""
            )
            for a in entry.findall(f"{atom}author"):
                ne = a.find(f"{atom}name")
                if ne is not None and ne.text:
                    authors.append(ne.text.strip())
            url_field = f"https://arxiv.org/abs/{arxiv_id}"
        except Exception as e:
            return ToolResult(
                False,
                f"arxiv 元数据拉取失败（id={arxiv_id}）：{e}",
                {"error": "arxiv_meta_failed", "arxiv_id": arxiv_id},
            )
    elif doi:
        try:
            async with httpx.AsyncClient(
                timeout=20.0,
                follow_redirects=True,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "studymate/1.0 (mailto:niklavs321@gmail.com)",
                },
            ) as client:
                r = await client.get(f"https://api.crossref.org/works/{doi}")
                r.raise_for_status()
                data = r.json()
            msg = data.get("message") or {}
            title = (msg.get("title") or [""])[0]
            abstract = msg.get("abstract") or ""
            # 去掉 jats 标签
            abstract = _re.sub(r"<[^>]+>", "", abstract).strip()
            for a in msg.get("author") or []:
                family = a.get("family") or ""
                given = a.get("given") or ""
                full = (given + " " + family).strip()
                if full:
                    authors.append(full)
            url_field = f"https://doi.org/{doi}"
        except Exception as e:
            return ToolResult(
                False,
                f"DOI 元数据拉取失败（{doi}）：{e}",
                {"error": "doi_meta_failed", "doi": doi},
            )

    if not title:
        title = arxiv_id or doi or raw_input

    # 判重（含 rejected）：手动贴 URL 导入此前完全不查库，同一篇能反复入库。
    dup = await find_existing_paper_any_status(
        ctx.session, {"title": title, "doi": doi, "arxiv_id": arxiv_id}
    )
    if dup is not None:
        return ToolResult(
            False,
            f"该文献已在库中（《{dup.title}》，状态 {dup.status.value}），未重复导入",
            {"error": "already_exists", "paper_id": dup.id, "status": dup.status.value},
        )

    paper = Paper(
        id=str(_uuid.uuid4()),
        title=title,
        authors=json.dumps(authors, ensure_ascii=False) if authors else None,
        abstract=abstract or None,
        doi=doi,
        arxiv_id=arxiv_id,
        url=url_field,
        source=source_enum,
        status=PaperStatus.found,
    )
    ctx.session.add(paper)
    await ctx.session.commit()
    await ctx.session.refresh(paper)

    # 排队下载
    try:
        task_id = await queue_download_task(ctx.session, paper)
        await ctx.session.commit()
        await enqueue_download(task_id)
    except Exception as e:
        return ToolResult(
            True,
            f"《{title[:60]}》已建条目（paper_id={paper.id}）但排队下载失败：{e}。"
            "可以稍后用 queue_paper_download 手动重试",
            {
                "paper_id": paper.id,
                "title": title,
                "download_queued": False,
                "error": str(e),
            },
        )

    return ToolResult(
        True,
        f"已新建《{title[:60]}》（paper_id={paper.id}）并排队下载，"
        f"用 wait_for_paper_pipeline 确认实际结果。",
        {
            "paper_id": paper.id,
            "title": title,
            "arxiv_id": arxiv_id,
            "doi": doi,
            "download_task_id": task_id,
            "authors_count": len(authors),
        },
    )


HANDLERS: dict[str, Any] = {
    "confirm_pending_downloads": _tool_confirm_downloads,
    "queue_paper_download": _tool_queue_download,
    "wait_for_paper_pipeline": _tool_wait_for_paper_pipeline,
    "import_paper_from_url": _tool_import_paper_from_url,
    "find_alternative_source": _tool_find_alternative_source,
    "replace_paper_url_and_retry": _tool_replace_paper_url_and_retry,
    "ingest_paper": _tool_ingest,
    "run_fulltext_search_pipeline": _tool_run_search_pipeline,
    "get_paper_tasks": _tool_get_paper_tasks,
}
