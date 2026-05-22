# 对话与会话管理：持久化消息与基于 LLM 的 SSE 流式回复。

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncGenerator

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.search_agent import SearchAgent
from app.agents.tool_registry import build_plan_steps, create_default_tool_registry
from app.agents.agent_loop import run_agent_loop
from app.agents.identity_loader import agent_identity_prompt
from app.agents.tool_router import ToolRouteDecision, resolve_tool
from app.api.tasks import _background_download, queue_download_task
from app.config import get_settings, llm_is_ready
from app.database import AsyncSessionLocal, get_db
from app.models.chat_candidate import (
    CandidateBatchStatus,
    CandidateItemStatus,
    ChatPaperBatch,
    ChatPaperCandidate,
)
from app.models.conversation import Conversation, Message
from app.models.agent_interaction import (
    AgentEventType,
    AgentPlanStatus,
    ChatAgentEvent,
    ChatAgentPlan,
)
from app.models.paper import Paper, PaperSource, PaperStatus
from app.providers import ProviderError, get_llm_provider
from app.rag.library_helpers import (
    enrich_rag_sources,
    extract_library_search_topic,
    get_library_stats,
    is_library_presence_query,
    load_vectorized_library_digest,
    rag_hint_message,
    search_papers_metadata,
)
from app.rag.paper_identity import expanded_search_limit, filter_new_paper_metas
from app.rag.retriever import Retriever
from app.schemas.chat import (
    AgentEventOut,
    AgentPlanOut,
    AgentTodoItemOut,
    ChatPaperBatchOut,
    ChatPaperCandidateOut,
    ChatStreamBody,
    ConversationListResponse,
    ConversationListItem,
    CreateConversationBody,
    CreateConversationResponse,
    MessageOut,
    MessagesListResponse,
    UpdateConversationBody,
)
from app.utils.logger import get_logger

router = APIRouter()
logger = get_logger(__name__)

_SEARCH_SOURCE_DEFAULT = ["arxiv", "pubmed"]
_TOOL_REGISTRY = create_default_tool_registry()


def _resolve_literature_sources(body: ChatStreamBody) -> list[str]:
    raw = body.sources
    if not raw:
        return list(_SEARCH_SOURCE_DEFAULT)
    allowed = {"arxiv", "semantic_scholar", "pubmed"}
    filtered = [s for s in raw if s in allowed]
    return filtered if filtered else list(_SEARCH_SOURCE_DEFAULT)


def _mode_system(mode: str) -> str:
    return agent_identity_prompt(mode=mode)


def _llm_configured() -> bool:
    return llm_is_ready(get_settings())


def _sse_bytes(payload: dict) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _conversation_list_item(conv: Conversation, message_count: int) -> ConversationListItem:
    return ConversationListItem(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        message_count=int(message_count),
    )


def _parse_authors(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x) for x in data if x]
    except Exception:
        pass
    return [x.strip() for x in re.split(r"[,;，、]", raw) if x.strip()]


def _paper_source(raw: object) -> PaperSource:
    s = str(raw or "arxiv").lower()
    if s in ("semantic_scholar", "semanticscholar"):
        return PaperSource.semanticscholar
    if s == "pubmed":
        return PaperSource.pubmed
    return PaperSource.arxiv


def _paper_from_search_meta(meta: dict) -> Paper:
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
        source=_paper_source(meta.get("source")),
        status=PaperStatus.found,
    )


def _candidate_out(candidate: ChatPaperCandidate, paper: Paper) -> ChatPaperCandidateOut:
    return ChatPaperCandidateOut(
        id=candidate.id,
        paper_id=paper.id,
        status=candidate.status.value if hasattr(candidate.status, "value") else str(candidate.status),
        task_id=candidate.task_id,
        title=paper.title or "",
        authors=_parse_authors(paper.authors),
        abstract=paper.abstract,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        url=paper.url,
        source=paper.source.value if paper.source else None,
        relevance_score=paper.relevance_score,
    )


def _plan_out(plan: ChatAgentPlan) -> AgentPlanOut:
    steps_raw = plan.steps or []
    steps: list[AgentTodoItemOut] = []
    for idx, raw in enumerate(steps_raw):
        if not isinstance(raw, dict):
            continue
        steps.append(
            AgentTodoItemOut(
                id=str(raw.get("id") or f"step-{idx + 1}"),
                title=str(raw.get("title") or "未命名步骤"),
                detail=str(raw.get("detail")) if raw.get("detail") is not None else None,
                status=str(raw.get("status") or "pending"),
                tool_name=str(raw.get("tool_name")) if raw.get("tool_name") else None,
                requires_confirmation=bool(raw.get("requires_confirmation")),
            )
        )
    return AgentPlanOut(
        id=plan.id,
        conversation_id=plan.conversation_id,
        assistant_message_id=plan.assistant_message_id,
        mode=plan.mode,
        goal=plan.goal,
        status=plan.status.value if hasattr(plan.status, "value") else str(plan.status),
        steps=steps,
    )


def _event_out(event: ChatAgentEvent) -> AgentEventOut:
    return AgentEventOut(
        id=event.id,
        event_type=event.event_type.value if hasattr(event.event_type, "value") else str(event.event_type),
        title=event.title,
        status=event.status,
        payload=event.payload or {},
        created_at=event.created_at,
    )


async def _batch_out(session: AsyncSession, batch: ChatPaperBatch) -> ChatPaperBatchOut:
    stmt = (
        select(ChatPaperCandidate, Paper)
        .join(Paper, Paper.id == ChatPaperCandidate.paper_id)
        .where(ChatPaperCandidate.batch_id == batch.id)
        .order_by(ChatPaperCandidate.created_at.asc())
    )
    rows = (await session.execute(stmt)).all()
    return ChatPaperBatchOut(
        id=batch.id,
        conversation_id=batch.conversation_id,
        assistant_message_id=batch.assistant_message_id,
        query=batch.query,
        status=batch.status.value if hasattr(batch.status, "value") else str(batch.status),
        candidates=[_candidate_out(candidate, paper) for candidate, paper in rows],
    )


async def _message_out(session: AsyncSession, message: Message) -> MessageOut:
    batch_result = await session.execute(
        select(ChatPaperBatch).where(ChatPaperBatch.assistant_message_id == message.id)
    )
    batch = batch_result.scalar_one_or_none()
    plan_result = await session.execute(
        select(ChatAgentPlan).where(ChatAgentPlan.assistant_message_id == message.id)
    )
    plan = plan_result.scalar_one_or_none()
    events_result = await session.execute(
        select(ChatAgentEvent)
        .where(ChatAgentEvent.assistant_message_id == message.id)
        .order_by(ChatAgentEvent.created_at.asc())
    )
    events = list(events_result.scalars().all())
    return MessageOut(
        id=message.id,
        conversation_id=message.conversation_id,
        role=message.role,
        content=message.content,
        created_at=message.created_at,
        candidate_batch=await _batch_out(session, batch) if batch else None,
        agent_plan=_plan_out(plan) if plan else None,
        agent_events=[_event_out(event) for event in events],
    )


def _looks_like_paper_download_request(message: str) -> bool:
    text = message.lower()
    has_paper = any(k in text for k in ("论文", "文章", "paper", "papers", "article", "articles"))
    has_action = any(k in text for k in ("下载", "找", "搜索", "检索", "download", "find", "search"))
    return has_paper and has_action


def _looks_like_confirm_request(message: str) -> bool:
    text = message.strip().lower()
    return any(k in text for k in ("确认", "下载这些", "下载剩余", "开始下载", "confirm", "download them"))


async def _latest_pending_batch(
    session: AsyncSession,
    conversation_id: str,
) -> ChatPaperBatch | None:
    result = await session.execute(
        select(ChatPaperBatch)
        .where(
            ChatPaperBatch.conversation_id == conversation_id,
            ChatPaperBatch.status == CandidateBatchStatus.pending,
        )
        .order_by(ChatPaperBatch.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _parse_search_request(message: str, sources: list[str]) -> tuple[str, int]:
    labels = {
        "arxiv": "arXiv",
        "semantic_scholar": "Semantic Scholar",
        "pubmed": "PubMed",
    }
    src_str = "、".join(labels.get(s, s) for s in sources)
    parsed_query = message.strip()
    parsed_max = 5
    m = re.search(r"(\d+)\s*(?:篇|个|papers?|articles?)", message, re.IGNORECASE)
    if m:
        parsed_max = int(m.group(1))
    try:
        llm = get_llm_provider()
        parse_prompt = f"""从用户的论文下载请求中提取搜索参数。
用户输入：{message}
本次将检索以下数据库：{src_str}。请给出适合上述各库检索的通用英文关键词（3–6 个词；若含 PubMed 可兼顾生物医学常用表达）。
只输出JSON，不要其他文字：
{{"query": "英文关键词短语", "max_results": 用户指定数量默认5最大20}}
示例：输入"帮我下载3篇代谢组学论文" 输出{{"query":"metabolomics analysis methods","max_results":3}}"""
        parse_resp = await llm.chat([{"role": "user", "content": parse_prompt}])
        clean = re.sub(r"```json|```", "", parse_resp).strip()
        parsed = json.loads(clean)
        parsed_query = str(parsed.get("query") or parsed_query).strip() or parsed_query
        parsed_max = int(parsed.get("max_results", parsed_max))
    except Exception as e:
        logger.warning("论文下载意图解析失败，使用原始查询: %s", e)
    return parsed_query, max(1, min(20, parsed_max))


async def _create_candidate_batch(
    session: AsyncSession,
    conversation_id: str,
    assistant_message_id: str,
    query: str,
    papers: list[dict],
    *,
    limit: int | None = None,
) -> ChatPaperBatch:
    fresh_papers, skipped_existing = await filter_new_paper_metas(
        session,
        papers,
        limit=limit,
    )
    batch = ChatPaperBatch(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        assistant_message_id=assistant_message_id,
        query=query,
        status=CandidateBatchStatus.pending if fresh_papers else CandidateBatchStatus.empty,
    )
    session.add(batch)
    if skipped_existing:
        logger.info(
            "跳过 %s 篇已在库内的外搜候选 query=%s",
            len(skipped_existing),
            query,
        )
    for meta in fresh_papers:
        paper = _paper_from_search_meta(meta)
        session.add(paper)
        session.add(
            ChatPaperCandidate(
                id=str(uuid.uuid4()),
                batch_id=batch.id,
                paper_id=paper.id,
                status=CandidateItemStatus.pending,
            )
        )
    await session.commit()
    return batch


async def _queue_candidate_downloads(
    session: AsyncSession,
    batch: ChatPaperBatch,
    background_tasks: BackgroundTasks,
) -> int:
    rows = (
        await session.execute(
            select(ChatPaperCandidate, Paper)
            .join(Paper, Paper.id == ChatPaperCandidate.paper_id)
            .where(
                ChatPaperCandidate.batch_id == batch.id,
                ChatPaperCandidate.status == CandidateItemStatus.pending,
            )
        )
    ).all()
    queued = 0
    for candidate, paper in rows:
        try:
            task_id = await queue_download_task(session, paper)
        except HTTPException as e:
            if e.status_code != 409:
                raise
            candidate.status = CandidateItemStatus.cancelled
            if paper.status == PaperStatus.found:
                paper.status = PaperStatus.rejected
            logger.info("跳过已在库内的下载候选 paper_id=%s", paper.id)
            continue
        candidate.status = CandidateItemStatus.queued
        candidate.task_id = task_id
        background_tasks.add_task(_background_download, task_id)
        queued += 1
    batch.status = CandidateBatchStatus.queued if queued else CandidateBatchStatus.empty
    await session.commit()
    return queued


async def _add_agent_event(
    session: AsyncSession,
    conversation_id: str,
    assistant_message_id: str,
    event_type: AgentEventType,
    title: str,
    status: str,
    payload: dict[str, Any] | None = None,
) -> ChatAgentEvent:
    event = ChatAgentEvent(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        assistant_message_id=assistant_message_id,
        event_type=event_type,
        title=title,
        status=status,
        payload=payload or {},
    )
    session.add(event)
    await session.commit()
    return event


async def _create_agent_plan(
    session: AsyncSession,
    conversation_id: str,
    assistant_message_id: str,
    goal: str,
    tool_name: str,
) -> ChatAgentPlan:
    plan = ChatAgentPlan(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        assistant_message_id=assistant_message_id,
        mode="plan",
        goal=goal,
        status=AgentPlanStatus.pending,
        steps=build_plan_steps(goal, tool_name),
    )
    session.add(plan)
    await session.commit()
    return plan


async def _prepare_candidate_batch_for_message(
    session: AsyncSession,
    conversation_id: str,
    assistant_message_id: str,
    message: str,
    sources: list[str],
) -> ChatPaperBatch:
    parsed_query, parsed_max = await _parse_search_request(message, sources)
    search_agent = SearchAgent(session)
    search_task = await search_agent.create_task(
        "search",
        {
            "query": parsed_query,
            "sources": sources,
            "max_results": expanded_search_limit(parsed_max),
            "confirm_before_download": True,
        },
        None,
    )
    search_out = await search_agent.execute(search_task)
    papers: list[dict] = list(search_out.get("papers") or [])
    return await _create_candidate_batch(
        session,
        conversation_id,
        assistant_message_id,
        parsed_query,
        papers,
        limit=parsed_max,
    )


def _format_rag_context(rows: list[dict]) -> str:
    parts: list[str] = []
    for i, r in enumerate(rows):
        text = str(r.get("text", ""))
        pid = str(r.get("paper_id", ""))
        title = str(r.get("title", "")).strip()
        src = str(r.get("source_type", "vector"))
        head = f"[{i + 1}]"
        if title:
            head += f" 《{title}》"
        parts.append(f"{head} {text}\n来源：paper_id={pid}（{src}）")
    return "\n\n".join(parts)


async def _rag_answer(
    session: AsyncSession,
    conversation_id: str,
    message: str,
    mode: str,
    *,
    tool_name: str = "ask_rag",
) -> tuple[list[str], list[dict], dict[str, Any]]:
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(10)
    )
    hist_result = await session.execute(stmt)
    history = list(reversed(list(hist_result.scalars().all())))

    openai_msgs: list[dict[str, str]] = [
        {"role": "system", "content": _mode_system(mode)},
    ]
    stats = await get_library_stats(session)
    top_k = 8 if mode == "analyze" else 8
    used_fallback = False
    presence_q = is_library_presence_query(message)
    search_topic = extract_library_search_topic(message)

    report = await Retriever().retrieve_report(
        search_topic if search_topic != message.strip() else message,
        top_k=top_k,
    )
    rows = list(report.chunks)

    meta_query = search_topic or message
    meta_rows = await search_papers_metadata(session, meta_query, limit=top_k)
    if meta_rows:
        seen_pids = {str(r.get("paper_id")) for r in rows}
        for m in meta_rows:
            pid = str(m.get("paper_id", ""))
            if pid and pid not in seen_pids:
                rows.append(m)
                seen_pids.add(pid)
        used_fallback = True
    elif not rows:
        meta_rows2 = await search_papers_metadata(session, message, limit=top_k)
        if meta_rows2:
            rows = meta_rows2
            used_fallback = True

    if tool_name == "summarize_library":
        digest = await load_vectorized_library_digest(session)
        if digest:
            openai_msgs.append(
                {
                    "role": "system",
                    "content": (
                        "以下是文献库中已完成向量化的全部文献摘要，请据此总结：\n\n"
                        f"{digest}"
                    ),
                }
            )
        elif rows:
            ctx = _format_rag_context(rows)
            openai_msgs.append(
                {
                    "role": "system",
                    "content": "以下是与问题相关的文献库内容：\n\n" + ctx,
                }
            )
    elif rows:
        ctx = _format_rag_context(rows)
        lead = (
            f"【系统已查询本地文献库】检索主题：「{search_topic}」。"
            f"共 {len(rows)} 条匹配记录。"
        )
        if presence_q:
            lead += "用户询问库内是否存在相关文献：请明确回答「有」或「没有」，并列出匹配文献标题。"
        openai_msgs.append(
            {
                "role": "system",
                "content": f"{lead}\n\n{ctx}\n\n请仅根据以上内容回答，勿声称无法访问文献库或外网数据库。",
            }
        )
    else:
        hint = rag_hint_message(stats, 0, used_fallback=used_fallback)
        if report.error:
            hint += f" 技术原因：{report.error}"
        stats_line = (
            f"【文献库统计】共 {stats.get('total', 0)} 篇，"
            f"已向量化 {stats.get('vectorized', 0)} 篇，"
            f"有 PDF {stats.get('with_pdf', 0)} 篇。"
        )
        if presence_q:
            answer_guide = (
                f"【系统已查询本地文献库】未在标题/摘要/向量片段中找到与「{search_topic}」明显匹配的文献。"
                f"{stats_line}\n"
                "请直接告诉用户：当前本地库内未检索到该主题相关文献（勿扯 PubMed/Google Scholar）。"
                "若向量化篇数为 0，说明需先在文献库完成导入与向量化。"
            )
        else:
            answer_guide = (
                f"【系统已查询本地文献库】未检索到与问题直接相关的片段。{stats_line}\n"
                f"{hint} 请据此如实说明，不要编造论文，不要使用外网数据库无法访问的套话。"
            )
        openai_msgs.append({"role": "system", "content": answer_guide})

    rag_sources = await enrich_rag_sources(session, rows)
    rag_meta: dict[str, Any] = {
        "hits": len(rag_sources),
        "vectorized_papers": stats.get("vectorized", 0),
        "total_papers": stats.get("total", 0),
        "used_fallback": used_fallback,
        "embed_ok": report.embed_ok,
        "search_ok": report.search_ok,
        "rerank_ok": report.rerank_ok,
        "hint": rag_hint_message(stats, len(rag_sources), used_fallback=used_fallback),
    }
    if report.error:
        rag_meta["error"] = report.error

    for m in history:
        if m.role in ("user", "assistant", "system"):
            openai_msgs.append({"role": m.role, "content": m.content})

    chunks: list[str] = []
    if not _llm_configured():
        chunks.append(
            "当前 LLM 未就绪：云厂商需配置 API Key；Ollama 需配置 Base URL（Key 可留空）。"
            "若在 Docker 内访问宿主机 Ollama，请使用 http://host.docker.internal:11434/v1 而非 localhost。"
        )
        return chunks, rag_sources, rag_meta

    llm = get_llm_provider()
    async for token in llm.chat_stream(openai_msgs):
        chunks.append(token)
    return chunks, rag_sources, rag_meta


async def _general_chat_answer(
    session: AsyncSession,
    conversation_id: str,
    message: str,
) -> tuple[list[str], list[dict], dict[str, Any]]:
    """不查文献库、不外搜，仅基于对话历史的一般回答。"""
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(10)
    )
    hist_result = await session.execute(stmt)
    history = list(reversed(list(hist_result.scalars().all())))

    openai_msgs: list[dict[str, str]] = [
        {
            "role": "system",
            "content": agent_identity_prompt(
                extra="【当前模式 · 一般对话】无需检索本地文献库或外网，直接回答用户即可。"
            ),
        },
    ]
    for m in history:
        if m.role in ("user", "assistant", "system"):
            openai_msgs.append({"role": m.role, "content": m.content})

    rag_meta: dict[str, Any] = {
        "hits": 0,
        "vectorized_papers": 0,
        "total_papers": 0,
        "used_fallback": False,
        "hint": "一般对话模式，未调用文献库检索。",
        "tool": "general_chat",
    }
    stats = await get_library_stats(session)
    rag_meta["vectorized_papers"] = stats.get("vectorized", 0)
    rag_meta["total_papers"] = stats.get("total", 0)

    chunks: list[str] = []
    if not _llm_configured():
        chunks.append("当前 LLM 未就绪，无法回答。")
        return chunks, [], rag_meta

    llm = get_llm_provider()
    async for token in llm.chat_stream(openai_msgs):
        chunks.append(token)
    return chunks, [], rag_meta


@router.post("/conversations", response_model=CreateConversationResponse)
async def create_conversation(
    body: CreateConversationBody,
    session: AsyncSession = Depends(get_db),
) -> CreateConversationResponse:
    """创建新会话。"""
    cid = str(uuid.uuid4())
    title = (body.title or "").strip() or "新会话"
    conv = Conversation(id=cid, title=title)
    session.add(conv)
    await session.commit()
    await session.refresh(conv)
    if conv.created_at is None:
        raise HTTPException(status_code=500, detail="会话创建时间缺失")
    return CreateConversationResponse(
        conversation_id=conv.id,
        created_at=conv.created_at,
    )


@router.get("/conversations", response_model=ConversationListResponse)
async def list_conversations(
    session: AsyncSession = Depends(get_db),
) -> ConversationListResponse:
    """列出所有会话及消息条数。"""
    msg_count_sq = (
        select(Message.conversation_id.label("conv_id"), func.count(Message.id).label("mc"))
        .group_by(Message.conversation_id)
        .subquery()
    )
    stmt = (
        select(Conversation, func.coalesce(msg_count_sq.c.mc, 0).label("message_count"))
        .outerjoin(msg_count_sq, Conversation.id == msg_count_sq.c.conv_id)
        .order_by(Conversation.updated_at.desc())
    )
    result = await session.execute(stmt)
    items: list[ConversationListItem] = []
    for conv, mc in result.all():
        items.append(_conversation_list_item(conv, int(mc)))
    return ConversationListResponse(items=items)


@router.patch("/conversations/{conv_id}", response_model=ConversationListItem)
async def update_conversation(
    conv_id: str,
    body: UpdateConversationBody,
    session: AsyncSession = Depends(get_db),
) -> ConversationListItem:
    """修改会话标题。"""
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="标题不能为空")
    r = await session.execute(select(Conversation).where(Conversation.id == conv_id))
    conv = r.scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    conv.title = title
    conv.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(conv)
    mc = await session.scalar(
        select(func.count()).select_from(Message).where(Message.conversation_id == conv_id)
    )
    return _conversation_list_item(conv, int(mc or 0))


@router.delete("/conversations/{conv_id}", status_code=204)
async def delete_conversation(
    conv_id: str,
    session: AsyncSession = Depends(get_db),
) -> Response:
    """删除会话及其消息。"""
    r = await session.execute(select(Conversation).where(Conversation.id == conv_id))
    conv = r.scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    await session.delete(conv)
    await session.commit()
    return Response(status_code=204)


@router.get("/conversations/{conv_id}/messages", response_model=MessagesListResponse)
async def list_messages(
    conv_id: str,
    session: AsyncSession = Depends(get_db),
) -> MessagesListResponse:
    """某会话下的历史消息（按时间正序）。"""
    r = await session.execute(select(Conversation).where(Conversation.id == conv_id))
    if r.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    stmt = (
        select(Message)
        .where(Message.conversation_id == conv_id)
        .order_by(Message.created_at.asc())
    )
    result = await session.execute(stmt)
    rows = list(result.scalars().all())
    return MessagesListResponse(items=[await _message_out(session, m) for m in rows])


@router.post("/candidate-batches/{batch_id}/items/{paper_id}/cancel", response_model=ChatPaperBatchOut)
async def cancel_candidate_download(
    batch_id: str,
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> ChatPaperBatchOut:
    """取消某个聊天候选论文的后续下载。"""
    batch = await session.get(ChatPaperBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="候选批次不存在")
    result = await session.execute(
        select(ChatPaperCandidate)
        .where(
            ChatPaperCandidate.batch_id == batch_id,
            ChatPaperCandidate.paper_id == paper_id,
        )
        .limit(1)
    )
    candidate = result.scalar_one_or_none()
    if candidate is None:
        raise HTTPException(status_code=404, detail="候选论文不存在")
    if candidate.status == CandidateItemStatus.queued:
        raise HTTPException(status_code=409, detail="该论文已进入下载队列")
    candidate.status = CandidateItemStatus.cancelled
    paper = await session.get(Paper, paper_id)
    if paper and paper.status == PaperStatus.found:
        paper.status = PaperStatus.rejected
    await session.commit()
    return await _batch_out(session, batch)


@router.post("/candidate-batches/{batch_id}/confirm", response_model=ChatPaperBatchOut)
async def confirm_candidate_downloads(
    batch_id: str,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> ChatPaperBatchOut:
    """确认下载某个候选批次中尚未取消的论文。"""
    batch = await session.get(ChatPaperBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="候选批次不存在")
    if batch.status != CandidateBatchStatus.pending:
        return await _batch_out(session, batch)
    await _queue_candidate_downloads(session, batch, background_tasks)
    return await _batch_out(session, batch)


@router.post("/plans/{plan_id}/confirm", response_model=MessageOut)
async def confirm_agent_plan(
    plan_id: str,
    session: AsyncSession = Depends(get_db),
) -> MessageOut:
    """确认 Plan 模式生成的计划；安全步骤立即执行，敏感步骤继续要求用户确认。"""
    plan = await session.get(ChatAgentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="计划不存在")
    message = await session.get(Message, plan.assistant_message_id)
    if message is None:
        raise HTTPException(status_code=404, detail="计划消息不存在")

    steps = list(plan.steps or [])
    tool_names = {str(s.get("tool_name") or "") for s in steps if isinstance(s, dict)}
    plan.status = AgentPlanStatus.approved
    await session.commit()

    await _add_agent_event(
        session,
        plan.conversation_id,
        plan.assistant_message_id,
        AgentEventType.tool_call,
        "确认计划",
        "success",
        {"plan_id": plan.id},
    )

    if "prepare_download_candidates" in tool_names:
        batch = await _prepare_candidate_batch_for_message(
            session,
            plan.conversation_id,
            plan.assistant_message_id,
            plan.goal,
            list(_SEARCH_SOURCE_DEFAULT),
        )
        await _add_agent_event(
            session,
            plan.conversation_id,
            plan.assistant_message_id,
            AgentEventType.confirmation_required,
            "等待确认下载范围",
            "pending",
            {"batch_id": batch.id, "kind": "paper_download_batch"},
        )
    else:
        plan.status = AgentPlanStatus.completed
        for step in steps:
            if isinstance(step, dict):
                step["status"] = "completed"
        plan.steps = steps
        await session.commit()

    return await _message_out(session, message)


@router.post("/stream")
async def chat_stream(
    body: ChatStreamBody,
    background_tasks: BackgroundTasks,
) -> StreamingResponse:
    """
    SSE 流式对话：先落库用户消息，再基于最近 10 条上下文调用 LLM；
    未配置 API Key 时返回友好提示，不抛 500。
    """

    async def event_gen() -> AsyncGenerator[bytes, None]:
        async with AsyncSessionLocal() as session:
            try:
                r = await session.execute(
                    select(Conversation).where(Conversation.id == body.conversation_id)
                )
                conv = r.scalar_one_or_none()
                if conv is None:
                    yield _sse_bytes({"type": "error", "content": "会话不存在"})
                    return

                user_msg = Message(
                    id=str(uuid.uuid4()),
                    conversation_id=body.conversation_id,
                    role="user",
                    content=body.message,
                )
                session.add(user_msg)
                conv.updated_at = datetime.now(timezone.utc)
                await session.commit()

                mode = body.mode or "ask"
                if mode == "chat":
                    mode = "ask"
                chunks: list[str] = []
                settings = get_settings()
                use_agent_loop = bool(settings.CHAT_USE_AGENT_LOOP) and mode in (
                    "ask",
                    "agent",
                )

                pending_batch = await _latest_pending_batch(session, body.conversation_id)
                if pending_batch and _looks_like_confirm_request(body.message):
                    queued = await _queue_candidate_downloads(
                        session,
                        pending_batch,
                        background_tasks,
                    )
                    assistant_text = f"已为剩余 {queued} 篇候选论文创建下载任务。你可以在右侧任务动态查看进度。"
                    chunks.append(assistant_text)
                    yield _sse_bytes({"type": "token", "content": assistant_text})

                elif mode == "plan":
                    lib_stats = await get_library_stats(session)
                    route_decision: ToolRouteDecision = await resolve_tool(
                        body.message,
                        mode,
                        library_stats=lib_stats,
                    )
                    selected_tool = route_decision.tool
                    yield _sse_bytes(
                        {
                            "type": "tool_route",
                            "content": {
                                "tool": selected_tool,
                                "method": route_decision.method,
                                "reason": route_decision.reason,
                                "confidence": route_decision.confidence,
                            },
                        }
                    )
                    tool = _TOOL_REGISTRY.get(selected_tool)
                    assistant_text = "我先把需求拆成可执行计划，请确认后我再继续执行安全步骤。"
                    chunks.append(assistant_text)
                    yield _sse_bytes({"type": "token", "content": assistant_text})
                    asst = Message(
                        id=str(uuid.uuid4()),
                        conversation_id=body.conversation_id,
                        role="assistant",
                        content=assistant_text,
                    )
                    session.add(asst)
                    conv.updated_at = datetime.now(timezone.utc)
                    await session.commit()
                    plan = await _create_agent_plan(
                        session,
                        body.conversation_id,
                        asst.id,
                        body.message,
                        selected_tool,
                    )
                    await _add_agent_event(
                        session,
                        body.conversation_id,
                        asst.id,
                        AgentEventType.tool_result,
                        "计划已生成",
                        "success",
                        {
                            "tool_name": tool.name if tool else selected_tool,
                            "requires_confirmation": any(
                                bool(s.get("requires_confirmation"))
                                for s in (plan.steps or [])
                                if isinstance(s, dict)
                            ),
                        },
                    )
                    yield _sse_bytes({"type": "agent_plan", "content": _plan_out(plan).model_dump(mode="json")})
                    yield _sse_bytes({"type": "done", "content": ""})
                    return

                elif use_agent_loop:
                    literature_sources = _resolve_literature_sources(body)
                    assistant_id = str(uuid.uuid4())
                    asst = Message(
                        id=assistant_id,
                        conversation_id=body.conversation_id,
                        role="assistant",
                        content="",
                    )
                    session.add(asst)
                    conv.updated_at = datetime.now(timezone.utc)
                    await session.commit()

                    yield _sse_bytes(
                        {
                            "type": "tool_route",
                            "content": {
                                "tool": "agent_loop",
                                "method": "llm",
                                "reason": "多步 Agent：根据意图自动选择与串联系统工具",
                            },
                        }
                    )

                    async for ev in run_agent_loop(
                        session,
                        conversation_id=body.conversation_id,
                        assistant_message_id=assistant_id,
                        user_message=body.message,
                        literature_sources=literature_sources,
                        background_tasks=background_tasks,
                    ):
                        if ev.type == "tool_call" and isinstance(ev.content, dict):
                            payload = ev.content
                            yield _sse_bytes({"type": "tool_call", "content": payload})
                            await _add_agent_event(
                                session,
                                body.conversation_id,
                                assistant_id,
                                AgentEventType.tool_call,
                                str(payload.get("title") or "工具调用"),
                                "running",
                                payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
                            )
                        elif ev.type == "tool_result" and isinstance(ev.content, dict):
                            payload = ev.content
                            yield _sse_bytes({"type": "tool_result", "content": payload})
                            st = str(payload.get("status") or "success")
                            await _add_agent_event(
                                session,
                                body.conversation_id,
                                assistant_id,
                                AgentEventType.tool_result,
                                str(payload.get("title") or "工具结果"),
                                st,
                                payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
                            )
                        elif ev.type == "skill_match" and isinstance(ev.content, dict):
                            yield _sse_bytes({"type": "skill_match", "content": ev.content})
                        elif ev.type in ("rag_meta", "sources", "paper_candidates"):
                            yield _sse_bytes({"type": ev.type, "content": ev.content})
                        elif ev.type == "token" and ev.content:
                            chunks.append(str(ev.content))
                            yield _sse_bytes({"type": "token", "content": ev.content})
                        elif ev.type == "error":
                            yield _sse_bytes({"type": "error", "content": str(ev.content)})
                            return
                        elif ev.type == "done":
                            pass

                    assistant_text = "".join(chunks)
                    asst.content = assistant_text
                    conv.updated_at = datetime.now(timezone.utc)
                    await session.commit()
                    yield _sse_bytes({"type": "done", "content": ""})
                    return

                else:
                    lib_stats = await get_library_stats(session)
                    route_decision: ToolRouteDecision = await resolve_tool(
                        body.message,
                        mode,
                        library_stats=lib_stats,
                    )
                    selected_tool = route_decision.tool
                    yield _sse_bytes(
                        {
                            "type": "tool_route",
                            "content": {
                                "tool": selected_tool,
                                "method": route_decision.method,
                                "reason": route_decision.reason,
                                "confidence": route_decision.confidence,
                            },
                        }
                    )

                    if (
                        mode in ("agent", "search")
                        and selected_tool == "prepare_download_candidates"
                    ):
                        literature_sources = _resolve_literature_sources(body)
                        labels = {
                            "arxiv": "arXiv",
                            "semantic_scholar": "Semantic Scholar",
                            "pubmed": "PubMed",
                        }
                        src_str = "、".join(labels.get(s, s) for s in literature_sources)
                        parsed_query, parsed_max = await _parse_search_request(
                            body.message,
                            literature_sources,
                        )

                        prog = f"正在调用工具 prepare_download_candidates：搜索候选论文 {parsed_query}（最多 {parsed_max} 篇；{src_str}）...\n"
                        chunks.append(prog)
                        assistant_id = str(uuid.uuid4())
                        yield _sse_bytes(
                            {
                                "type": "tool_call",
                                "content": {
                                    "id": str(uuid.uuid4()),
                                    "event_type": "tool_call",
                                    "title": "搜索候选论文",
                                    "status": "running",
                                    "payload": {
                                        "tool_name": "prepare_download_candidates",
                                        "query": parsed_query,
                                        "max_results": parsed_max,
                                    },
                                },
                            }
                        )
                        yield _sse_bytes({"type": "token", "content": prog})
                        asst = Message(
                            id=assistant_id,
                            conversation_id=body.conversation_id,
                            role="assistant",
                            content="",
                        )
                        session.add(asst)
                        await session.commit()
                        batch = await _prepare_candidate_batch_for_message(
                            session,
                            body.conversation_id,
                            assistant_id,
                            body.message,
                            literature_sources,
                        )
                        tail = (
                            f"找到 {len((await _batch_out(session, batch)).candidates)} 篇候选论文。请先检查列表，"
                            "可取消不需要的条目，然后确认下载剩余文章。"
                        )
                        chunks.append(tail)
                        yield _sse_bytes({"type": "token", "content": tail})
                        assistant_text = "".join(chunks)
                        asst.content = assistant_text
                        conv.updated_at = datetime.now(timezone.utc)
                        await session.commit()
                        event = await _add_agent_event(
                            session,
                            body.conversation_id,
                            asst.id,
                            AgentEventType.tool_result,
                            "候选论文已准备好",
                            "success",
                            {"tool_name": "prepare_download_candidates", "batch_id": batch.id},
                        )
                        yield _sse_bytes(
                            {"type": "tool_result", "content": _event_out(event).model_dump(mode="json")}
                        )
                        yield _sse_bytes(
                            {
                                "type": "paper_candidates",
                                "content": (await _batch_out(session, batch)).model_dump(
                                    mode="json"
                                ),
                            }
                        )
                        yield _sse_bytes({"type": "done", "content": ""})
                        return
                    elif selected_tool == "general_chat":
                        try:
                            answer_chunks, chat_rag_sources, rag_meta = await _general_chat_answer(
                                session,
                                body.conversation_id,
                                body.message,
                            )
                        except ProviderError as e:
                            yield _sse_bytes({"type": "error", "content": str(e)})
                            return
                        except Exception as e:
                            yield _sse_bytes({"type": "error", "content": str(e)})
                            return
                        yield _sse_bytes({"type": "rag_meta", "content": rag_meta})
                        for token in answer_chunks:
                            chunks.append(token)
                            yield _sse_bytes({"type": "token", "content": token})
                    else:
                        if mode == "agent":
                            tool_titles = {
                                "ask_rag": "检索本地文献库",
                                "summarize_library": "总结文献库",
                                "research_suggest_angles": "检索文献并给研究建议",
                                "general_chat": "一般对话",
                            }
                            event_payload = {
                                "id": str(uuid.uuid4()),
                                "event_type": "tool_call",
                                "title": tool_titles.get(selected_tool, "检索本地文献库"),
                                "status": "running",
                                "payload": {
                                    "tool_name": selected_tool,
                                    "route_method": route_decision.method,
                                    "route_reason": route_decision.reason,
                                },
                            }
                            yield _sse_bytes({"type": "tool_call", "content": event_payload})
                        try:
                            answer_chunks, chat_rag_sources, rag_meta = await _rag_answer(
                                session,
                                body.conversation_id,
                                body.message,
                                "analyze" if mode == "analyze" else "ask",
                                tool_name=selected_tool,
                            )
                        except ProviderError as e:
                            yield _sse_bytes({"type": "error", "content": str(e)})
                            return
                        except Exception as e:
                            yield _sse_bytes({"type": "error", "content": str(e)})
                            return
                        yield _sse_bytes({"type": "rag_meta", "content": rag_meta})
                        for token in answer_chunks:
                            chunks.append(token)
                            yield _sse_bytes({"type": "token", "content": token})
                        if chat_rag_sources:
                            yield _sse_bytes({"type": "sources", "content": chat_rag_sources})

                assistant_text = "".join(chunks)
                asst = Message(
                    id=str(uuid.uuid4()),
                    conversation_id=body.conversation_id,
                    role="assistant",
                    content=assistant_text,
                )
                session.add(asst)
                conv.updated_at = datetime.now(timezone.utc)
                await session.commit()

                yield _sse_bytes({"type": "done", "content": ""})
            except Exception as e:
                yield _sse_bytes({"type": "error", "content": str(e)})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        background=background_tasks,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
