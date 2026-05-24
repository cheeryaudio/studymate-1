# Agent 可执行工具：对话中调用以操作文献库、任务、RAG、外搜、图谱等。
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.analyze_agent import AnalyzeAgent
from app.agents.orchestrator import Orchestrator
from app.agents.search_agent import SearchAgent
from app.api.papers import _run_preprocess_and_vectorize
from app.api.tasks import queue_download_task
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.rag.library_helpers import (
    extract_library_search_topic,
    get_library_stats,
    load_vectorized_library_digest,
    search_papers_metadata,
)
from app.rag.paper_identity import expanded_search_limit
from app.utils.logger import get_logger
from app.utils.paper_delete import hard_delete_paper

logger = get_logger(__name__)


@dataclass
class AgentContext:
    session: AsyncSession
    conversation_id: str
    assistant_message_id: str
    user_message: str
    literature_sources: list[str]
    background_tasks: BackgroundTasks


@dataclass
class ToolResult:
    ok: bool
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    sse_events: list[dict[str, Any]] = field(default_factory=list)


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_library_overview",
        "description": "获取文献库统计与最近文献标题列表",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "list_papers",
        "description": "按状态或关键词列出文献（标题/摘要模糊匹配）",
        "parameters": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "可选，搜索关键词"},
                "status": {
                    "type": "string",
                    "description": "可选：downloaded|pending_review|vectorized|rejected 等",
                },
                "limit": {"type": "integer", "description": "最多返回条数，默认 15"},
            },
        },
    },
    {
        "name": "search_local_library",
        "description": "在本地文献库元数据中搜索与主题相关的文献（不走向量）",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索主题/关键词"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "query_library_rag",
        "description": (
            "基于已向量化文献做语义检索并生成回答（RAG）。"
            "用户要求检索 N 篇/条时，请设置 top_k=N（1-30）。"
            "未指定 top_k 时使用设置页默认值。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "要问文献库的问题"},
                "top_k": {
                    "type": "integer",
                    "description": "本次召回片段上限（1-30），默认用配置 RAG_TOP_K",
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "set_rag_top_k",
        "description": (
            "将 RAG 默认 Top-K 写入系统配置（后续未指定 top_k 的 query_library_rag 使用）。"
            "用户明确要求「找 N 篇」时，也可仅在 query_library_rag 传 top_k=N。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "top_k": {"type": "integer", "description": "1-30"},
            },
            "required": ["top_k"],
        },
    },
    {
        "name": "search_external_papers",
        "description": "从 arXiv/PubMed 等外网检索新论文，生成下载候选列表（需用户界面确认后下载）",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "英文检索关键词短语"},
                "max_results": {"type": "integer", "description": "默认 5，最大 20"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "confirm_pending_downloads",
        "description": "确认当前会话中待确认的候选论文，开始下载",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "queue_paper_download",
        "description": "为指定 paper_id 创建单篇 PDF 下载任务",
        "parameters": {
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    },
    {
        "name": "analyze_paper",
        "description": "分析已下载文献的相关性并更新状态",
        "parameters": {
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    },
    {
        "name": "ingest_paper",
        "description": "将文献送入预处理+向量化流水线（入库到向量库）",
        "parameters": {
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    },
    {
        "name": "list_tasks",
        "description": "列出最近的后台任务状态",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
        },
    },
    {
        "name": "summarize_library",
        "description": "汇总已向量化文献库的标题与摘要",
        "parameters": {
            "type": "object",
            "properties": {
                "focus": {"type": "string", "description": "可选，关注方向"},
            },
        },
    },
    {
        "name": "suggest_research_angles",
        "description": "基于本地文献库给出研究切入点（先 RAG 检索）",
        "parameters": {
            "type": "object",
            "properties": {"topic": {"type": "string"}},
            "required": ["topic"],
        },
    },
    {
        "name": "extract_knowledge_graph",
        "description": "从一篇或全部已向量化文献抽取知识图谱（后台任务）",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string", "description": "单篇；与 all_vectorized 二选一"},
                "all_vectorized": {"type": "boolean", "description": "是否处理全部已向量化文献"},
            },
        },
    },
    {
        "name": "run_fulltext_search_pipeline",
        "description": "外网检索并自动跑下载+分析流水线（耗时，适合批量）",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "delete_paper",
        "description": (
            "从文献库永久删除单篇文献（含 PDF、向量与元数据，不可恢复）。"
            "须先 list_papers/search_local_library 定位 paper_id，"
            "并向用户说明将删哪篇，用户明确同意后再传 confirmed=true。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string", "description": "要删除的文献 ID"},
                "confirmed": {
                    "type": "boolean",
                    "description": "用户已明确确认删除时为 true",
                },
            },
            "required": ["paper_id", "confirmed"],
        },
    },
    {
        "name": "delete_papers",
        "description": (
            "批量永久删除多篇文献（不可恢复）。"
            "须先列出目标并请用户确认，再传 confirmed=true 与 paper_ids。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "要删除的文献 ID 列表，最多 20 篇",
                },
                "confirmed": {
                    "type": "boolean",
                    "description": "用户已明确确认删除时为 true",
                },
            },
            "required": ["paper_ids", "confirmed"],
        },
    },
]


def tools_prompt_block() -> str:
    lines = ["可用工具（name / 说明 / 参数）："]
    for t in TOOL_SPECS:
        params = json.dumps(t.get("parameters", {}), ensure_ascii=False)
        lines.append(f"- {t['name']}: {t['description']} 参数 schema: {params}")
    return "\n".join(lines)


async def _find_paper(session: AsyncSession, paper_id: str) -> Paper | None:
    return await session.get(Paper, paper_id.strip())


async def execute_tool(
    ctx: AgentContext,
    name: str,
    arguments: dict[str, Any],
) -> ToolResult:
    args = arguments or {}
    try:
        if name == "get_library_overview":
            return await _tool_library_overview(ctx)
        if name == "list_papers":
            return await _tool_list_papers(ctx, args)
        if name == "search_local_library":
            return await _tool_search_local(ctx, args)
        if name == "query_library_rag":
            return await _tool_query_rag(ctx, args)
        if name == "set_rag_top_k":
            return await _tool_set_rag_top_k(ctx, args)
        if name == "search_external_papers":
            return await _tool_search_external(ctx, args)
        if name == "confirm_pending_downloads":
            return await _tool_confirm_downloads(ctx)
        if name == "queue_paper_download":
            return await _tool_queue_download(ctx, args)
        if name == "analyze_paper":
            return await _tool_analyze(ctx, args)
        if name == "ingest_paper":
            return await _tool_ingest(ctx, args)
        if name == "list_tasks":
            return await _tool_list_tasks(ctx, args)
        if name == "summarize_library":
            return await _tool_summarize_library(ctx, args)
        if name == "suggest_research_angles":
            return await _tool_suggest_angles(ctx, args)
        if name == "extract_knowledge_graph":
            return await _tool_extract_graph(ctx, args)
        if name == "run_fulltext_search_pipeline":
            return await _tool_run_search_pipeline(ctx, args)
        if name == "delete_paper":
            return await _tool_delete_paper(ctx, args)
        if name == "delete_papers":
            return await _tool_delete_papers(ctx, args)
        return ToolResult(False, f"未知工具：{name}", {"error": "unknown_tool"})
    except Exception as e:
        logger.exception("[agent_executor] tool %s failed", name)
        return ToolResult(False, f"工具 {name} 执行失败：{e}", {"error": str(e)})


async def _tool_library_overview(ctx: AgentContext) -> ToolResult:
    stats = await get_library_stats(ctx.session)
    result = await ctx.session.execute(
        select(Paper).order_by(Paper.updated_at.desc()).limit(12)
    )
    papers = list(result.scalars().all())
    titles = [
        f"- [{p.status.value}] {p.title or '无标题'} (id={p.id})"
        for p in papers
    ]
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
        {"paper_id": r["paper_id"], "title": r.get("title"), "text": r.get("text", "")[:300]}
        for r in rows
    ]
    return ToolResult(
        True,
        f"找到 {len(papers)} 篇可能相关的本地文献。",
        {"papers": papers, "query": topic or query},
    )


async def _tool_query_rag(ctx: AgentContext, args: dict) -> ToolResult:
    from app.rag.library_rag import answer_library_question
    from app.rag.rag_settings import clamp_rag_top_k

    question = (args.get("question") or ctx.user_message).strip()
    raw_top_k = args.get("top_k")
    top_k = clamp_rag_top_k(int(raw_top_k)) if raw_top_k is not None else None
    chunks, sources, rag_meta = await answer_library_question(
        ctx.session,
        ctx.conversation_id,
        question,
        "ask",
        tool_name="ask_rag",
        top_k=top_k,
    )
    answer = "".join(chunks)
    sse: list[dict] = [{"type": "rag_meta", "content": rag_meta}]
    if sources:
        sse.append({"type": "sources", "content": sources})
    return ToolResult(
        True,
        answer[:2000] if answer else "RAG 未生成文本（请检查 LLM/向量库配置）。",
        {"answer": answer, "sources": sources, "rag_meta": rag_meta},
        sse_events=sse,
    )


async def _tool_set_rag_top_k(ctx: AgentContext, args: dict) -> ToolResult:
    from pathlib import Path

    from app.config import reload_settings
    from app.providers.registry import clear_provider_caches
    from app.rag.rag_settings import clamp_rag_top_k
    from app.utils.env_file import merge_env_updates

    try:
        top_k = clamp_rag_top_k(int(args.get("top_k")))
    except (TypeError, ValueError):
        return ToolResult(False, "top_k 须为 1-30 的整数。", {"error": "invalid_top_k"})
    env_path = Path(__file__).resolve().parent.parent.parent / ".env"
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


async def _tool_search_external(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.chat import _batch_out, _create_candidate_batch, _parse_search_request

    query = (args.get("query") or "").strip()
    if query:
        parsed_query = query
        parsed_max = max(1, min(20, int(args.get("max_results") or 5)))
    else:
        parsed_query, parsed_max = await _parse_search_request(
            ctx.user_message, ctx.literature_sources
        )

    search_agent = SearchAgent(ctx.session)
    search_task = await search_agent.create_task(
        "search",
        {
            "query": parsed_query,
            "sources": ctx.literature_sources,
            "max_results": expanded_search_limit(parsed_max),
            "confirm_before_download": True,
        },
        None,
    )
    search_out = await search_agent.execute(search_task)
    papers = list(search_out.get("papers") or [])
    batch = await _create_candidate_batch(
        ctx.session,
        ctx.conversation_id,
        ctx.assistant_message_id,
        parsed_query,
        papers,
        limit=parsed_max,
    )

    batch_out = await _batch_out(ctx.session, batch)
    n = len(batch_out.candidates)
    sse = [
        {
            "type": "paper_candidates",
            "content": batch_out.model_dump(mode="json"),
        }
    ]
    summary = (
        f"外网检索完成，找到 {n} 篇新的候选。请用户在界面勾选后说「确认下载」或调用 confirm_pending_downloads。"
        if n
        else "外网检索完成，但搜到的结果都已在库内或与本批次重复，未生成新的下载候选。"
    )
    return ToolResult(
        True,
        summary,
        {"batch_id": batch.id, "count": n, "query": parsed_query},
        sse_events=sse,
    )


async def _tool_confirm_downloads(ctx: AgentContext) -> ToolResult:
    from app.api.chat import _latest_pending_batch, _queue_candidate_downloads

    batch = await _latest_pending_batch(ctx.session, ctx.conversation_id)
    if batch is None:
        return ToolResult(False, "当前会话没有待确认的下载候选批次。", {})
    n = await _queue_candidate_downloads(ctx.session, batch, ctx.background_tasks)
    return ToolResult(True, f"已为 {n} 篇候选创建下载任务，可在任务动态查看进度。", {"queued": n})


async def _tool_queue_download(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.tasks import _background_download

    paper = await _find_paper(ctx.session, str(args.get("paper_id", "")))
    if paper is None:
        return ToolResult(False, "文献不存在。", {})
    task_id = await queue_download_task(ctx.session, paper)
    await ctx.session.commit()
    ctx.background_tasks.add_task(_background_download, task_id)
    return ToolResult(
        True,
        f"已创建下载任务 task_id={task_id}，文献《{paper.title or paper.id}》。",
        {"task_id": task_id, "paper_id": paper.id},
    )


async def _tool_analyze(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.tasks import _background_analyze

    paper = await _find_paper(ctx.session, str(args.get("paper_id", "")))
    if paper is None:
        return ToolResult(False, "文献不存在。", {})
    if paper.status != PaperStatus.downloaded:
        return ToolResult(
            False,
            f"文献状态为 {paper.status.value}，分析需要 downloaded。",
            {},
        )
    task_id = str(uuid.uuid4())
    task = AgentTask(
        id=task_id,
        task_type=TaskType.analyze,
        status=TaskStatus.pending,
        input_data={"paper_id": paper.id},
        related_paper_id=paper.id,
    )
    ctx.session.add(task)
    await ctx.session.commit()
    ctx.background_tasks.add_task(_background_analyze, task_id)
    return ToolResult(True, f"已排队分析任务 {task_id}。", {"task_id": task_id})


async def _tool_ingest(ctx: AgentContext, args: dict) -> ToolResult:
    paper = await _find_paper(ctx.session, str(args.get("paper_id", "")))
    if paper is None:
        return ToolResult(False, "文献不存在。", {})
    if not (paper.local_path or "").strip():
        return ToolResult(False, "文献尚无 PDF，请先下载。", {})
    paper.status = PaperStatus.preprocessing
    paper.updated_at = datetime.now(timezone.utc)
    await ctx.session.commit()
    ctx.background_tasks.add_task(_run_preprocess_and_vectorize, paper.id)
    return ToolResult(
        True,
        f"已开始预处理+向量化：《{paper.title or paper.id}》，完成后状态为 vectorized。",
        {"paper_id": paper.id},
    )


async def _tool_list_tasks(ctx: AgentContext, args: dict) -> ToolResult:
    limit = min(int(args.get("limit") or 10), 30)
    result = await ctx.session.execute(
        select(AgentTask).order_by(AgentTask.created_at.desc()).limit(limit)
    )
    tasks = list(result.scalars().all())
    lines = [
        f"- {t.task_type.value} {t.status.value} paper={t.related_paper_id or '-'} id={t.id}"
        for t in tasks
    ]
    return ToolResult(True, f"最近 {len(lines)} 条任务。", {"tasks": lines})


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


async def _tool_suggest_angles(ctx: AgentContext, args: dict) -> ToolResult:
    topic = (args.get("topic") or ctx.user_message).strip()
    rag = await _tool_query_rag(ctx, {"question": f"基于文献库，与「{topic}」相关的已有研究有哪些？"})
    return ToolResult(
        True,
        f"已检索文献库上下文。\n{rag.summary[:1500]}",
        {"rag": rag.data},
        sse_events=rag.sse_events,
    )


async def _tool_extract_graph(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.graph import _run_graph_batch, _run_graph_task

    if args.get("all_vectorized"):
        result = await ctx.session.execute(
            select(Paper.id).where(Paper.status == PaperStatus.vectorized)
        )
        paper_ids = [row[0] for row in result.all()]
        if not paper_ids:
            return ToolResult(False, "没有已向量化文献。", {})
        task_ids = []
        for pid in paper_ids:
            tid = str(uuid.uuid4())
            task_ids.append(tid)
            ctx.session.add(
                AgentTask(
                    id=tid,
                    task_type=TaskType.graph,
                    status=TaskStatus.pending,
                    input_data={"paper_id": pid},
                    related_paper_id=pid,
                )
            )
        await ctx.session.commit()
        ctx.background_tasks.add_task(_run_graph_batch, task_ids, paper_ids, 2)
        return ToolResult(True, f"已为 {len(paper_ids)} 篇文献排队图谱抽取。", {"count": len(paper_ids)})

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "请提供 paper_id 或 all_vectorized=true。", {})
    task_id = str(uuid.uuid4())
    ctx.session.add(
        AgentTask(
            id=task_id,
            task_type=TaskType.graph,
            status=TaskStatus.pending,
            input_data={"paper_id": pid},
            related_paper_id=pid,
        )
    )
    await ctx.session.commit()
    ctx.background_tasks.add_task(_run_graph_task, task_id, pid)
    return ToolResult(True, f"已排队图谱抽取任务 {task_id}。", {"task_id": task_id})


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
    ctx.background_tasks.add_task(_background_search, task_id)
    return ToolResult(
        True,
        f"已启动外网检索+下载分析流水线 task_id={task_id}，query={query}。",
        {"task_id": task_id},
    )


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
        return ToolResult(False, "请提供 paper_ids 列表。", {"error": "missing_paper_ids"})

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
