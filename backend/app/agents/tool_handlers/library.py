# Agent tool implementations grouped by domain.
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.agents.tool_runtime import AgentContext, ToolResult
from app.agents.tool_support import BACKEND_ROOT, _fire_and_forget
from app.models.paper import Paper, PaperStatus
from app.queue import (
    enqueue_preprocess_vectorize,
)
from app.rag.library_helpers import (
    extract_library_search_topic,
    get_library_stats,
    load_vectorized_library_digest,
    search_papers_metadata,
)
from app.utils.logger import get_logger
from app.utils.paper_delete import hard_delete_paper

logger = get_logger("app.agents.agent_executor")


async def _tool_library_overview(ctx: AgentContext) -> ToolResult:
    stats = await get_library_stats(ctx.session)
    result = await ctx.session.execute(
        select(Paper).order_by(Paper.updated_at.desc()).limit(12)
    )
    papers = list(result.scalars().all())
    titles = [f"- [{p.status.value}] {p.title or '无标题'} (id={p.id})" for p in papers]
    summary = (
        f"文献库共 {stats['total']} 篇，已向量化 {stats['vectorized']} 篇，"
        f"有 PDF {stats['with_pdf']} 篇，流水线待处理 {stats['pending_pipeline']} 篇。"
    )
    return ToolResult(
        True,
        summary,
        {"stats": stats, "recent_titles": titles},
    )


async def _tool_list_papers(ctx: AgentContext, args: dict) -> ToolResult:
    limit = min(int(args.get("limit") or 15), 30)
    keyword = (args.get("keyword") or "").strip()
    status_raw = (args.get("status") or "").strip()
    if keyword:
        rows = await search_papers_metadata(ctx.session, keyword, limit=limit)
        items = [
            {
                "paper_id": r["paper_id"],
                "title": r.get("title", ""),
                "snippet": r.get("text", "")[:200],
            }
            for r in rows
        ]
        return ToolResult(
            True,
            f"关键词「{keyword}」匹配 {len(items)} 篇。",
            {"papers": items},
        )
    stmt = select(Paper).order_by(Paper.updated_at.desc()).limit(limit)
    if status_raw:
        try:
            st = PaperStatus(status_raw)
            stmt = stmt.where(Paper.status == st)
        except ValueError:
            pass
    result = await ctx.session.execute(stmt)
    papers = list(result.scalars().all())
    items = [
        {
            "paper_id": p.id,
            "title": p.title,
            "status": p.status.value,
            "arxiv_id": p.arxiv_id,
        }
        for p in papers
    ]
    return ToolResult(True, f"列出 {len(items)} 篇文献。", {"papers": items})


async def _tool_search_local(ctx: AgentContext, args: dict) -> ToolResult:
    query = (args.get("query") or ctx.user_message).strip()
    topic = extract_library_search_topic(query)
    limit = min(int(args.get("limit") or 10), 20)
    rows = await search_papers_metadata(ctx.session, topic or query, limit=limit)
    if not rows:
        return ToolResult(
            True,
            f"本地库未在标题/摘要中找到与「{topic or query}」明显匹配的文献。",
            {"papers": [], "query": topic or query},
        )
    papers = [
        {
            "paper_id": r["paper_id"],
            "title": r.get("title"),
            "text": r.get("text", "")[:300],
        }
        for r in rows
    ]
    return ToolResult(
        True,
        f"找到 {len(papers)} 篇可能相关的本地文献。",
        {"papers": papers, "query": topic or query},
    )


async def _tool_query_rag(ctx: AgentContext, args: dict) -> ToolResult:
    """Agentic RAG：agent 驱动检索（可拆 sub_queries）→ 工具回灌召回质量评分 →
    agent 自行判断 strong 直接答 / weak|empty 改写重检。检索内核只检索不生成 prose
    （agent 会基于 sources 自己合成答案），避免「工具内慢 LLM 生成 + agent 再合成」双重生成。
    """
    from app.rag.library_rag import retrieve_library_sources
    from app.rag.rag_settings import clamp_rag_top_k

    raw_top_k = args.get("top_k")
    top_k = clamp_rag_top_k(int(raw_top_k)) if raw_top_k is not None else None
    topic_id = (str(args.get("topic_id") or "").strip()) or None
    strategy = (str(args.get("strategy") or "hybrid").strip().lower()) or "hybrid"
    if strategy not in ("vector", "graph", "hybrid"):
        return ToolResult(
            False, f"strategy 非法：{strategy}", {"error": "bad_strategy"}
        )

    # ---- 检索前 query planning：agent 可传 sub_queries 拆复杂/多跳问题 ----
    raw_subs = args.get("sub_queries")
    queries: list[str] = []
    if isinstance(raw_subs, list):
        for q in raw_subs:
            s = str(q or "").strip()
            if s:
                queries.append(s)
    queries = queries[:4]  # 防止 agent 一次拆爆，浪费检索
    if not queries:
        single = (args.get("question") or ctx.user_message or "").strip()
        if not single:
            return ToolResult(
                False, "question / sub_queries 均为空。", {"error": "empty_question"}
            )
        queries = [single]

    # ---- 逐子查询检索（共享 ctx.session 串行）→ 合并去重 → grade 取最好一档 ----
    GRADE_RANK = {"empty": 0, "weak": 1, "partial": 2, "strong": 3}
    merged: list[dict] = []
    seen: set[tuple[str, str]] = set()
    per_query_meta: list[dict] = []
    best_grade = "empty"
    last_meta: dict = {}
    for q in queries:
        sources, rag_meta = await retrieve_library_sources(
            ctx.session, q, top_k=top_k, topic_id=topic_id, strategy=strategy
        )
        last_meta = rag_meta
        g = str(rag_meta.get("grade") or "empty")
        if GRADE_RANK.get(g, 0) > GRADE_RANK.get(best_grade, 0):
            best_grade = g
        per_query_meta.append(
            {
                "query": q,
                "grade": g,
                "hits": rag_meta.get("hits", 0),
                "score_stats": rag_meta.get("score_stats"),
            }
        )
        for s in sources:
            key = (str(s.get("paper_id") or ""), str(s.get("text") or "")[:80])
            if key in seen:
                continue
            seen.add(key)
            merged.append(s)

    # 汇总 rag_meta：以最后一条为底，覆盖聚合后的 hits/grade + 子查询明细
    agg_meta = dict(last_meta)
    agg_meta["hits"] = len(merged)
    agg_meta["grade"] = best_grade
    if len(queries) > 1:
        agg_meta["sub_queries"] = per_query_meta

    sse: list[dict] = [{"type": "rag_meta", "content": agg_meta}]
    if merged:
        sse.append({"type": "sources", "content": merged})

    # ---- observation：召回片段 + 质量评分 + 自评指引（弱则提示改写重检）----
    stats = agg_meta.get("score_stats") or {}
    grade_zh = {
        "strong": "充分",
        "partial": "中等",
        "weak": "偏弱",
        "empty": "未命中",
    }.get(best_grade, best_grade)
    if merged:
        # _trim_tool_obs_data 会把每条 source 截到 ~200 字并整体硬截到 4000，足够引用
        ctx_lines = []
        for i, s in enumerate(merged):
            title = str(s.get("title") or "").strip()
            text = str(s.get("text") or "").strip()
            head = f"[{i + 1}]" + (f" 《{title}》" if title else "")
            ctx_lines.append(f"{head} {text}")
        if best_grade in ("weak", "empty"):
            guidance = (
                "\n\n⚠ 召回质量偏弱：这些片段可能不足以可靠作答。请换更具体或不同表述的 query"
                "（必要时把 strategy 从 hybrid 换成 vector，或拆成 sub_queries）重新调用一次"
                " query_library_rag；同一问题重检至多 2 次。重检仍无改善再如实告知用户库内相关"
                "资料有限——不要用低相关片段硬凑答案。"
            )
        elif best_grade == "partial":
            guidance = (
                "\n\n召回质量中等：若现有片段已足以回答即可作答；若关键点缺失，"
                "可补一次更聚焦的检索。"
            )
        else:
            guidance = ""
        top = stats.get("top_score")
        summary = (
            f"已检索到 {len(merged)} 个相关片段（召回质量：{grade_zh}"
            + (f"，最高相关分 {top}" if top is not None else "")
            + "）。请据此作答并标注对应文献。\n\n"
            + "\n\n".join(ctx_lines)
            + guidance
        )
    else:
        summary = (
            "本地文献库未检索到与该问题相关的片段（召回质量：未命中）。请换不同表述或换"
            " strategy 重检一次；若仍为空，如实告知用户库内暂无相关文献，不要编造，"
            "也不要说去查 PubMed/Google Scholar。"
        )
    return ToolResult(
        True,
        summary,
        {"sources": merged, "rag_meta": agg_meta},
        sse_events=sse,
    )


async def _tool_set_rag_top_k(ctx: AgentContext, args: dict) -> ToolResult:

    from app.config import reload_settings
    from app.providers.registry import clear_provider_caches
    from app.rag.rag_settings import clamp_rag_top_k
    from app.utils.env_file import merge_env_updates

    try:
        top_k = clamp_rag_top_k(int(args.get("top_k")))
    except (TypeError, ValueError):
        return ToolResult(False, "top_k 须为 1-30 的整数。", {"error": "invalid_top_k"})
    env_path = BACKEND_ROOT / ".env"
    try:
        merge_env_updates(env_path, {"RAG_TOP_K": str(top_k)})
        reload_settings()
        clear_provider_caches()
    except OSError as e:
        return ToolResult(False, f"写入配置失败：{e}", {"error": str(e)})
    return ToolResult(
        True,
        f"已将 RAG 默认 Top-K 设为 {top_k}。后续 query_library_rag 未传 top_k 时将使用该值。",
        {"top_k": top_k},
    )


async def _tool_summarize_library(ctx: AgentContext, args: dict) -> ToolResult:
    digest = await load_vectorized_library_digest(ctx.session)
    if not digest:
        stats = await get_library_stats(ctx.session)
        return ToolResult(
            True,
            f"尚无已向量化文献（库内共 {stats.get('total', 0)} 篇）。",
            {"digest": ""},
        )
    focus = (args.get("focus") or "").strip()
    head = f"关注方向：{focus}\n\n" if focus else ""
    return ToolResult(True, "已加载文献库摘要。", {"digest": head + digest[:8000]})


async def _tool_delete_paper(ctx: AgentContext, args: dict) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除不可恢复。请先列出目标文献并请用户明确回复「确认删除」，再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    paper_id = str(args.get("paper_id") or "").strip()
    if not paper_id:
        return ToolResult(False, "请提供 paper_id。", {"error": "missing_paper_id"})
    out = await hard_delete_paper(ctx.session, paper_id)
    if not out.get("ok"):
        return ToolResult(False, f"文献不存在：{paper_id}", {"paper_id": paper_id})
    title = out.get("title") or paper_id
    return ToolResult(
        True,
        f"已永久删除《{title}》（id={paper_id}）。",
        {"deleted": [{"paper_id": paper_id, "title": title}]},
    )


async def _tool_delete_papers(ctx: AgentContext, args: dict) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "批量删除不可恢复。请先列出目标并请用户明确确认，再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    raw_ids = args.get("paper_ids") or []
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    paper_ids = [str(p).strip() for p in raw_ids if str(p).strip()][:20]
    if not paper_ids:
        return ToolResult(
            False, "请提供 paper_ids 列表。", {"error": "missing_paper_ids"}
        )

    deleted: list[dict[str, str]] = []
    not_found: list[str] = []
    for pid in paper_ids:
        out = await hard_delete_paper(ctx.session, pid)
        if out.get("ok"):
            deleted.append({"paper_id": pid, "title": str(out.get("title") or pid)})
        else:
            not_found.append(pid)

    if not deleted:
        return ToolResult(
            False,
            f"未删除任何文献（{len(not_found)} 篇不存在或已删除）。",
            {"deleted": [], "not_found": not_found},
        )
    summary = f"已永久删除 {len(deleted)} 篇文献。"
    if not_found:
        summary += f" {len(not_found)} 篇未找到：{', '.join(not_found[:5])}"
    return ToolResult(
        True,
        summary,
        {"deleted": deleted, "not_found": not_found},
    )


async def _tool_get_paper_detail(ctx: AgentContext, args: dict) -> ToolResult:
    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})
    data = {
        "paper_id": paper.id,
        "title": paper.title,
        "authors": paper.authors,
        "abstract": (paper.abstract or "")[:2000],
        "status": paper.status.value,
        "source": paper.source.value if paper.source else None,
        "arxiv_id": paper.arxiv_id,
        "doi": paper.doi,
        "url": paper.url,
        "local_path": paper.local_path,
        "relevance_score": paper.relevance_score,
        "created_at": paper.created_at.isoformat() if paper.created_at else None,
        "updated_at": paper.updated_at.isoformat() if paper.updated_at else None,
    }
    return ToolResult(True, f"《{paper.title}》状态={paper.status.value}。", data)


async def _tool_get_paper_text(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.papers import _ensure_paper_text

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})

    max_chars = max(200, min(int(args.get("max_chars") or 8000), 30000))
    try:
        extracted = _ensure_paper_text(paper)
    except Exception as e:
        # _ensure_paper_text raises HTTPException; surface its detail
        detail = getattr(e, "detail", None) or str(e)
        return ToolResult(
            False, f"无法抽取正文：{detail}", {"paper_id": pid, "error": str(detail)}
        )
    text = (extracted.content or "").strip()
    truncated = len(text) > max_chars
    body = text[:max_chars]
    summary = f"《{paper.title}》正文 {len(text)} 字符"
    if truncated:
        summary += f"（已截断到前 {max_chars}）"
    return ToolResult(
        True,
        summary,
        {
            "paper_id": pid,
            "title": paper.title,
            "text": body,
            "total_chars": len(text),
            "truncated": truncated,
        },
    )


async def _tool_list_pending_papers(ctx: AgentContext, args: dict) -> ToolResult:
    limit = max(1, min(int(args.get("limit") or 20), 50))
    stmt = (
        select(Paper)
        .where(Paper.status == PaperStatus.pending_review)
        .order_by(Paper.relevance_score.desc().nullslast(), Paper.updated_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    rows = list(rs.scalars().all())
    items = [
        {
            "paper_id": p.id,
            "title": p.title,
            "relevance_score": p.relevance_score,
            "arxiv_id": p.arxiv_id,
        }
        for p in rows
    ]
    return ToolResult(True, f"待审核 {len(items)} 篇。", {"papers": items})


async def _tool_force_paper_status(ctx: AgentContext, args: dict) -> ToolResult:

    from app.api.papers import (
        _move_pending_to_vectorize_job,
    )

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "强制改写文献状态会触发后续流水线，请先说明改成什么状态、有何影响，得到用户确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    pid = str(args.get("paper_id") or "").strip()
    status_raw = str(args.get("status") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    if not status_raw:
        return ToolResult(False, "缺少 status。", {"error": "missing_status"})
    try:
        new_status = PaperStatus(status_raw)
    except ValueError:
        return ToolResult(
            False,
            f"未知状态：{status_raw}。可选 found/downloaded/analyzing/pending_review/preprocessing/vectorized/rejected/failed。",
            {"error": "invalid_status"},
        )

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})

    prev = paper.status
    paper.status = new_status
    paper.updated_at = datetime.now(UTC)
    await ctx.session.commit()

    triggered: list[str] = []
    if prev == PaperStatus.pending_review and new_status == PaperStatus.preprocessing:
        _fire_and_forget(
            asyncio.to_thread(_move_pending_to_vectorize_job, pid),
            label="_move_pending_to_vectorize_job",
        )
        triggered.append("move_pending_to_vectorize")
    if new_status == PaperStatus.preprocessing:
        await enqueue_preprocess_vectorize(pid)
        triggered.append("preprocess_and_vectorize")

    note = ("，已触发后续：" + ", ".join(triggered)) if triggered else ""
    return ToolResult(
        True,
        f"《{paper.title or pid}》状态 {prev.value} → {new_status.value}{note}。",
        {
            "paper_id": pid,
            "prev_status": prev.value,
            "new_status": new_status.value,
            "triggered": triggered,
        },
    )


async def _tool_find_papers_by_entities(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.paper import Paper
    from app.rag.graph_retriever import find_candidate_papers

    question = str(args.get("question") or ctx.user_message or "").strip()
    if not question:
        return ToolResult(False, "缺少 question。", {"error": "empty_question"})
    try:
        top_k = max(1, min(int(args.get("top_k") or 8), 30))
    except (TypeError, ValueError):
        top_k = 8

    candidates = await find_candidate_papers(ctx.session, question, top_k=top_k)
    if not candidates.votes:
        return ToolResult(
            True,
            f"从问题里抽到 {len(candidates.extracted_terms)} 个候选实体词："
            f"{candidates.extracted_terms}，但图谱里 0 匹配。"
            "可能这些实体的论文还没跑过 extract_knowledge_graph，或确实库内无相关",
            {
                "extracted_terms": candidates.extracted_terms,
                "matched_entities": candidates.matched_entities,
                "papers": [],
            },
        )

    pids = [v.paper_id for v in candidates.votes]
    rs = await ctx.session.execute(select(Paper).where(Paper.id.in_(pids)))
    title_map = {p.id: (p.title or p.id) for p in rs.scalars().all()}

    items = [
        {
            "paper_id": v.paper_id,
            "title": title_map.get(v.paper_id, v.paper_id),
            "vote_score": v.score,
            "matched_entities": v.matched_entities,
        }
        for v in candidates.votes
    ]
    head = (
        f"问题里抽到的实体词 {candidates.extracted_terms}；"
        f"匹配图谱实体 {candidates.matched_entities}；"
        f"投票出 {len(items)} 篇候选。"
    )
    return ToolResult(
        True,
        head
        + "\n"
        + "\n".join(
            f"  {i+1}. score={it['vote_score']:.2f} {it['title'][:60]} ← {it['matched_entities'][:3]}"
            for i, it in enumerate(items[:10])
        ),
        {
            "extracted_terms": candidates.extracted_terms,
            "matched_entities": candidates.matched_entities,
            "papers": items,
        },
    )


async def _tool_update_paper_metadata(ctx: AgentContext, args: dict) -> ToolResult:

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})

    changed: list[str] = []
    if "title" in args and args.get("title") is not None:
        new_t = str(args["title"]).strip()
        if new_t and new_t != paper.title:
            paper.title = new_t
            changed.append("title")
    if "abstract" in args and args.get("abstract") is not None:
        new_a = str(args["abstract"]).strip()
        if new_a != (paper.abstract or ""):
            paper.abstract = new_a
            changed.append("abstract")
    if "doi" in args and args.get("doi") is not None:
        new_d = str(args["doi"]).strip() or None
        if new_d != paper.doi:
            paper.doi = new_d
            changed.append("doi")
    if "arxiv_id" in args and args.get("arxiv_id") is not None:
        new_x = str(args["arxiv_id"]).strip() or None
        if new_x != paper.arxiv_id:
            paper.arxiv_id = new_x
            changed.append("arxiv_id")
    if "authors" in args and args.get("authors") is not None:
        raw = args["authors"]
        if isinstance(raw, list):
            authors_str = json.dumps(
                [str(x).strip() for x in raw if str(x).strip()],
                ensure_ascii=False,
            )
        else:
            authors_str = str(raw).strip()
        if authors_str != (paper.authors or ""):
            paper.authors = authors_str
            changed.append("authors")

    if not changed:
        return ToolResult(
            True, "没有需要更新的字段。", {"paper_id": pid, "changed": []}
        )

    paper.updated_at = datetime.now(UTC)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已更新《{paper.title or pid}》的字段：{', '.join(changed)}",
        {"paper_id": pid, "changed": changed},
    )


async def _tool_search_within_paper(ctx: AgentContext, args: dict) -> ToolResult:
    from app.rag.retriever import Retriever

    pid = str(args.get("paper_id") or "").strip()
    query = str(args.get("query") or "").strip()
    if not pid or not query:
        return ToolResult(
            False, "paper_id 和 query 都必填。", {"error": "missing_args"}
        )
    try:
        top_k = max(1, min(int(args.get("top_k") or 6), 20))
    except (TypeError, ValueError):
        top_k = 6

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})
    if paper.status != PaperStatus.vectorized:
        return ToolResult(
            False,
            f"该论文还没向量化（当前 {paper.status.value}），无法做单篇片段检索；"
            "先 ingest_paper 走完流水线",
            {"error": "not_vectorized", "current_status": paper.status.value},
        )

    report = await Retriever().retrieve_report(
        query, top_k=top_k, filter_paper_ids=[pid]
    )
    chunks = report.chunks
    if not chunks:
        return ToolResult(
            True,
            f"在《{paper.title or pid}》中未检索到与「{query}」相关的片段（embed_ok={report.embed_ok}, search_ok={report.search_ok}）。",
            {"paper_id": pid, "query": query, "chunks": []},
        )

    items = [
        {
            "score": round(float(c.get("score") or 0), 3),
            "text": str(c.get("text") or "")[:600],
        }
        for c in chunks
    ]
    head = f"在《{paper.title or pid}》中找到 {len(items)} 个相关片段：\n" + "\n".join(
        f"  {i+1}. ({it['score']}) {it['text'][:160]}…"
        for i, it in enumerate(items[:5])
    )
    return ToolResult(
        True,
        head,
        {"paper_id": pid, "title": paper.title, "query": query, "chunks": items},
    )


async def _tool_find_similar_papers(ctx: AgentContext, args: dict) -> ToolResult:
    """读源论文所有片段向量求均值 → Qdrant 找最近邻 → 按 paper_id 聚合."""
    from qdrant_client import AsyncQdrantClient
    from qdrant_client.http import models as qm

    from app.config import get_settings as _gs
    from app.rag.collection_names import current_chunks_collection

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    try:
        top_k = max(1, min(int(args.get("top_k") or 5), 20))
    except (TypeError, ValueError):
        top_k = 5

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})
    if paper.status != PaperStatus.vectorized:
        return ToolResult(
            False,
            f"该论文还没向量化（{paper.status.value}），无法找邻居。",
            {"error": "not_vectorized"},
        )

    settings = _gs()
    collection = current_chunks_collection()
    client = AsyncQdrantClient(url=settings.QDRANT_URL)
    try:
        # 拉源论文的所有片段向量
        offset = None
        vectors: list[list[float]] = []
        for _ in range(20):  # 最多 20 页
            scroll = await client.scroll(
                collection_name=collection,
                scroll_filter=qm.Filter(
                    must=[
                        qm.FieldCondition(
                            key="paper_id", match=qm.MatchValue(value=pid)
                        )
                    ]
                ),
                limit=64,
                offset=offset,
                with_payload=False,
                with_vectors=True,
            )
            pts, offset = scroll
            for pt in pts:
                if pt.vector and isinstance(pt.vector, list):
                    vectors.append(list(pt.vector))
            if offset is None:
                break

        if not vectors:
            return ToolResult(
                False,
                f"该论文在 Qdrant 里找不到任何片段（collection={collection}）。",
                {"error": "no_vectors_in_qdrant"},
            )

        dim = len(vectors[0])
        avg = [sum(v[i] for v in vectors) / len(vectors) for i in range(dim)]

        # 找最近邻，limit 给大一些（每篇可能多片段）
        resp = await client.query_points(
            collection_name=collection,
            query=avg,
            limit=top_k * 6,
        )
        hits = resp.points

        # 聚合到 paper_id：每篇取最高分 + 命中片段数
        by_paper: dict[str, dict[str, Any]] = {}
        for h in hits:
            pl = h.payload or {}
            opid = str(pl.get("paper_id") or "")
            if not opid or opid == pid:
                continue
            cur = by_paper.setdefault(opid, {"max_score": 0.0, "hits": 0})
            cur["max_score"] = max(cur["max_score"], float(h.score))
            cur["hits"] += 1

    finally:
        await client.close()

    if not by_paper:
        return ToolResult(
            True,
            f"《{paper.title or pid}》在库里没有相似论文（库内向量很少时常见）。",
            {"paper_id": pid, "similar": []},
        )

    # 按 max_score 降序
    ranked = sorted(by_paper.items(), key=lambda kv: -kv[1]["max_score"])[:top_k]
    # 拉标题
    target_ids = [opid for opid, _ in ranked]
    rs = await ctx.session.execute(select(Paper).where(Paper.id.in_(target_ids)))
    title_map = {p.id: (p.title or p.id) for p in rs.scalars().all()}

    items = [
        {
            "paper_id": opid,
            "title": title_map.get(opid, opid),
            "max_score": round(info["max_score"], 3),
            "matching_chunks": info["hits"],
        }
        for opid, info in ranked
    ]
    head = f"《{paper.title or pid}》最相似的 {len(items)} 篇：\n" + "\n".join(
        f"  {i+1}. ({it['max_score']:.2f}) {it['title'][:60]} ({it['matching_chunks']} 段命中)"
        for i, it in enumerate(items)
    )
    return ToolResult(True, head, {"paper_id": pid, "similar": items})


HANDLERS: dict[str, Any] = {
    "get_library_overview": _tool_library_overview,
    "list_papers": _tool_list_papers,
    "search_local_library": _tool_search_local,
    "query_library_rag": _tool_query_rag,
    "find_papers_by_entities": _tool_find_papers_by_entities,
    "set_rag_top_k": _tool_set_rag_top_k,
    "update_paper_metadata": _tool_update_paper_metadata,
    "search_within_paper": _tool_search_within_paper,
    "find_similar_papers": _tool_find_similar_papers,
    "summarize_library": _tool_summarize_library,
    "get_paper_detail": _tool_get_paper_detail,
    "get_paper_text": _tool_get_paper_text,
    "list_pending_papers": _tool_list_pending_papers,
    "force_paper_status": _tool_force_paper_status,
    "delete_paper": _tool_delete_paper,
    "delete_papers": _tool_delete_papers,
}
