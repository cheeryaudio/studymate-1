# 对话与会话管理：持久化消息与基于 LLM 的 SSE 流式回复。

from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, AsyncIterator

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user
from app.models.user import User

from app.agents.search_agent import SearchAgent
from app.queue import enqueue_download
from app.agents.tool_registry import build_plan_steps, create_default_tool_registry
from app.agents.agent_loop import run_agent_loop
from app.agents.identity_loader import agent_identity_prompt
from app.agents.tool_router import ToolRouteDecision, resolve_tool
from app.api.tasks import _background_download, queue_download_task
from app.chat.conversation_title import (
    generate_conversation_title,
    is_placeholder_conversation_title,
)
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
from app.models.paper import Paper, PaperStatus, paper_source_from_raw
from app.providers import ProviderError, get_llm_provider
from app.rag.library_helpers import get_library_stats
from app.rag.paper_identity import expanded_search_limit, filter_new_paper_metas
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
from app.utils.chat_uploads import save_chat_image
from app.utils.logger import get_logger

router = APIRouter()
logger = get_logger(__name__)

_SEARCH_SOURCE_DEFAULT = ["openalex", "arxiv", "pubmed"]
_TOOL_REGISTRY = create_default_tool_registry()


def _resolve_literature_sources(body: ChatStreamBody) -> list[str]:
    s = get_settings()
    # Google Scholar（经 SerpApi）仅在用户在设置里启用且配置了 key 时才可用
    gs_on = bool(s.LITERATURE_GOOGLE_SCHOLAR_ENABLED) and bool((s.SERPAPI_KEY or "").strip())
    default = list(_SEARCH_SOURCE_DEFAULT)
    if gs_on and "google_scholar" not in default:
        default.append("google_scholar")
    raw = body.sources
    if not raw:
        return default
    allowed = {"openalex", "arxiv", "semantic_scholar", "pubmed"}
    if gs_on:
        allowed.add("google_scholar")
    filtered = [src for src in raw if src in allowed]
    return filtered if filtered else default


def _mode_system(mode: str) -> str:
    return agent_identity_prompt(mode=mode)


def _llm_configured() -> bool:
    return llm_is_ready(get_settings())


async def _maybe_autotitle_conversation(
    session: AsyncSession,
    conv: Conversation,
    user_message: str,
) -> str | None:
    """首条用户消息后，将占位标题替换为精炼标题。"""
    if not is_placeholder_conversation_title(conv.title):
        return None
    user_count = await session.scalar(
        select(func.count())
        .select_from(Message)
        .where(
            Message.conversation_id == conv.id,
            Message.role == "user",
        )
    )
    if int(user_count or 0) != 1:
        return None
    title = await generate_conversation_title(user_message)
    conv.title = title
    conv.updated_at = datetime.now(timezone.utc)
    await session.commit()
    return title


def _sse_bytes(payload: dict) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


# SSE 注释行：浏览器 EventSource 与 fetch+stream 解析器都会跳过；nginx 看见字节
# 就不会触发 proxy_read_timeout。用作 keepalive 心跳。
_SSE_KEEPALIVE: bytes = b": keepalive\n\n"
_HEARTBEAT_SENTINEL: object = object()


async def _iter_with_heartbeat(
    agen: AsyncIterator[Any],
    interval: float = 20.0,
) -> AsyncGenerator[Any, None]:
    """转发 agen 的事件；任意 interval 秒无事件就 yield `_HEARTBEAT_SENTINEL`。

    用 asyncio.Queue 解耦生产者与消费者：生产者协程跑 `async for`，主迭代用
    wait_for 拉队列。TimeoutError 即心跳；其它异常通过队列回放。
    """

    queue: asyncio.Queue = asyncio.Queue()
    _END = object()

    async def _producer() -> None:
        try:
            async for ev in agen:
                await queue.put(("ev", ev))
        except BaseException as e:  # noqa: BLE001 — 转发到主任务统一处理
            await queue.put(("err", e))
        finally:
            await queue.put(("end", _END))

    task = asyncio.create_task(_producer())
    try:
        while True:
            try:
                kind, val = await asyncio.wait_for(queue.get(), timeout=interval)
            except asyncio.TimeoutError:
                yield _HEARTBEAT_SENTINEL
                continue
            if kind == "end":
                return
            if kind == "err":
                raise val  # type: ignore[misc]
            yield val
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass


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
        source=paper_source_from_raw(meta.get("source")),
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
    # 历史上同一条 assistant message 偶尔会有多条 batch/plan（agent 并行调用 search 时遗留），
    # 用 order_by + limit 1 取最新一条，避免 scalar_one_or_none 在多行情况下抛 MultipleResultsFound
    # 把整页消息接口炸成 500、对话"看起来消失"。
    batch_result = await session.execute(
        select(ChatPaperBatch)
        .where(ChatPaperBatch.assistant_message_id == message.id)
        .order_by(ChatPaperBatch.created_at.desc())
        .limit(1)
    )
    batch = batch_result.scalars().first()
    plan_result = await session.execute(
        select(ChatAgentPlan)
        .where(ChatAgentPlan.assistant_message_id == message.id)
        .order_by(ChatAgentPlan.created_at.desc())
        .limit(1)
    )
    plan = plan_result.scalars().first()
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


async def _parse_search_request(
    message: str,
    sources: list[str],
    *,
    research_focus: str = "",
) -> tuple[str, int]:
    """提取 arxiv/PubMed 等数据库要用的英文关键词与数量。

    若提供 research_focus（来自用户长期记忆的 goal/fact），会把它注入提示词，
    让 LLM 把用户的具体研究方向编入关键词，避免出现"survey"这种宽泛词。
    """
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
        focus_block = ""
        if research_focus.strip():
            focus_block = (
                "\n\n用户长期研究方向（必须把对应领域词编入关键词，否则会拉到无关论文）：\n"
                f"{research_focus.strip()}\n"
            )
        parse_prompt = f"""从用户的论文下载请求中提取搜索参数。
用户输入：{message}
本次将检索以下数据库：{src_str}。请给出适合上述各库检索的通用英文关键词（3–6 个词；若含 PubMed 可兼顾生物医学常用表达）。{focus_block}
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


async def _filter_papers_by_relevance(
    user_request: str,
    papers: list[dict],
    threshold: float,
    *,
    research_focus: str = "",
) -> tuple[list[dict], list[dict]]:
    """让 LLM 对照用户当前请求 + 长期研究方向评估每篇候选的相关性，剔除明显跑题的结果。

    返回 (保留, 剔除)。LLM 失败时返回原列表不做过滤，保持降级可用。
    剔除项形如 {"title", "score", "reason", "source"}，便于上层写入 agent 事件。
    """
    if not papers:
        return [], []
    try:
        llm = get_llm_provider()
    except Exception as e:
        logger.warning("无法获取 LLM，跳过相关性过滤: %s", e)
        return papers, []

    items_json = json.dumps(
        [
            {
                "i": idx,
                "title": (p.get("title") or "")[:300],
                "abstract": (p.get("abstract") or "")[:600],
            }
            for idx, p in enumerate(papers)
        ],
        ensure_ascii=False,
    )

    focus_block = ""
    if research_focus.strip():
        focus_block = (
            "\n用户长期研究方向（来自记忆，权重高于本次请求文字本身）：\n"
            f"{research_focus.strip()}\n"
        )

    prompt = f"""判断每篇候选论文与用户检索意图的相关性。

用户本次请求（可能为中文，请理解其真实意图）：
{user_request}
{focus_block}
候选论文（JSON 数组，i 是索引）：
{items_json}

评分标准（按【请求 ∩ 长期方向】严格判定，宁缺勿滥）：
- 1.0：明确直接相关（主题、方法或问题与用户请求和研究方向都高度吻合）
- 0.7：相关方向但子领域不同
- 0.4：边缘相关（仅共享关键词；对用户研究方向几乎无价值）
- 0.0：完全不相关（即使共享某个泛词如 survey/analysis 也算不相关）

只输出 JSON，不要其他文字。结构：
{{"scores":[{{"i":索引,"score":0.0到1.0的浮点数,"reason":"10字以内中文理由"}}]}}"""

    try:
        resp = await llm.chat([{"role": "user", "content": prompt}])
        clean = re.sub(r"```json|```", "", resp).strip()
        parsed = json.loads(clean)
        raw_scores = parsed.get("scores") or []
        score_map: dict[int, tuple[float, str]] = {}
        for s in raw_scores:
            if isinstance(s, dict) and "i" in s:
                try:
                    idx = int(s["i"])
                    score = float(s.get("score", 0.0))
                except (TypeError, ValueError):
                    continue
                score_map[idx] = (score, str(s.get("reason") or ""))
    except Exception as e:
        logger.warning("相关性过滤 LLM 解析失败，跳过过滤: %s", e)
        return papers, []

    kept: list[dict] = []
    rejected: list[dict] = []
    for idx, p in enumerate(papers):
        score, reason = score_map.get(idx, (1.0, ""))
        if score >= threshold:
            kept.append(p)
        else:
            rejected.append(
                {
                    "title": p.get("title") or "",
                    "score": round(score, 2),
                    "reason": reason,
                    "source": p.get("source") or "",
                    "url": p.get("url") or "",
                }
            )
    return kept, rejected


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
    # 同一条 assistant message 可能因为 agent 并行 / 多轮 search_external_papers 触发多次。
    # 如果已有 pending batch，复用（更新 query + 追加新候选），避免插出多条 batch 导致 MultipleResultsFound。
    existing_q = await session.execute(
        select(ChatPaperBatch)
        .where(ChatPaperBatch.assistant_message_id == assistant_message_id)
        .order_by(ChatPaperBatch.created_at.desc())
        .limit(1)
    )
    batch = existing_q.scalars().first()
    if batch is None:
        batch = ChatPaperBatch(
            id=str(uuid.uuid4()),
            conversation_id=conversation_id,
            assistant_message_id=assistant_message_id,
            query=query,
            status=CandidateBatchStatus.pending if fresh_papers else CandidateBatchStatus.empty,
        )
        session.add(batch)
    else:
        # 合并 query（拼接），状态按新候选决定
        if query and query not in (batch.query or ""):
            batch.query = (batch.query + " | " + query) if batch.query else query
        if fresh_papers and batch.status == CandidateBatchStatus.empty:
            batch.status = CandidateBatchStatus.pending
    if skipped_existing:
        logger.info(
            "跳过 %s 篇已在库内的外搜候选 query=%s",
            len(skipped_existing),
            query,
        )
    # 先把所有 paper INSERT flush 落库，再加 candidate。否则 SQLAlchemy 的
    # unit-of-work 可能把 candidate INSERT 排在 paper 之前 —— 开启 foreign_keys=ON
    # 之后会立即触发 FOREIGN KEY constraint failed。
    new_papers: list[Paper] = []
    for meta in fresh_papers:
        paper = _paper_from_search_meta(meta)
        session.add(paper)
        new_papers.append(paper)
    if new_papers:
        await session.flush()
    for paper in new_papers:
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
        await enqueue_download(task_id)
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
    # 拉长期研究方向，注入查询构造 + 相关性过滤两步
    research_focus = ""
    try:
        from app.agents.memory_store import get_research_focus

        research_focus = await get_research_focus(session)
    except Exception as e:
        logger.warning("读 research focus 失败：%s", e)

    parsed_query, parsed_max = await _parse_search_request(
        message, sources, research_focus=research_focus
    )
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

    settings = get_settings()
    if settings.CHAT_SEARCH_RELEVANCE_GATE and papers:
        kept, rejected = await _filter_papers_by_relevance(
            message,
            papers,
            settings.CHAT_SEARCH_RELEVANCE_THRESHOLD,
            research_focus=research_focus,
        )
        if rejected:
            logger.info(
                "相关性过滤：保留 %s/%s 篇 query=%r threshold=%s rejected=%s",
                len(kept),
                len(papers),
                parsed_query,
                settings.CHAT_SEARCH_RELEVANCE_THRESHOLD,
                [(r["title"][:60], r["score"]) for r in rejected],
            )
            await _add_agent_event(
                session,
                conversation_id,
                assistant_message_id,
                AgentEventType.tool_result,
                f"已剔除 {len(rejected)} 篇与请求不相关的检索结果",
                "success",
                {
                    "kind": "relevance_filter",
                    "threshold": settings.CHAT_SEARCH_RELEVANCE_THRESHOLD,
                    "kept": len(kept),
                    "total": len(papers),
                    "rejected": rejected,
                },
            )
        papers = kept

    return await _create_candidate_batch(
        session,
        conversation_id,
        assistant_message_id,
        parsed_query,
        papers,
        limit=parsed_max,
    )


async def _rag_answer(
    session: AsyncSession,
    conversation_id: str,
    message: str,
    mode: str,
    *,
    tool_name: str = "ask_rag",
) -> tuple[list[str], list[dict], dict[str, Any]]:
    from app.rag.library_rag import answer_library_question

    return await answer_library_question(
        session,
        conversation_id,
        message,
        mode,
        tool_name=tool_name,
    )


@router.post("/conversations", response_model=CreateConversationResponse)
async def create_conversation(
    body: CreateConversationBody,
    session: AsyncSession = Depends(get_db),
) -> CreateConversationResponse:
    """创建新会话。"""
    cid = str(uuid.uuid4())
    title = (body.title or "").strip() or "新对话"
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
    user: User = Depends(get_current_user),  # auth gate (IDOR hardening)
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
    user: User = Depends(get_current_user),  # auth gate (IDOR hardening)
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
                # 用户消息为空（含纯空白）时立即给引导，不要白白跑一轮 agent —— 既费 token
                # 又会让 LLM 幻觉"看起来你发送了一个表情符号"
                if not (body.message or "").strip() and not (body.images or []):
                    yield _sse_bytes(
                        {
                            "type": "token",
                            "content": "请输入你想问的内容，例如：『查文献库统计』『最近 5 篇论文』『总结 Self-RAG 这篇』。",
                        }
                    )
                    yield _sse_bytes({"type": "done", "content": ""})
                    return

                r = await session.execute(
                    select(Conversation).where(Conversation.id == body.conversation_id)
                )
                conv = r.scalar_one_or_none()
                if conv is None:
                    yield _sse_bytes({"type": "error", "content": "会话不存在"})
                    return

                # 用户附带的图：解码 + 存盘 + 把 web URL 追加到正文末尾（让历史气泡可以
                # 重新加载图），同时把原 base64 data URL 透传给 agent_loop 给 LLM vision 用
                image_web_urls: list[str] = []
                image_data_urls: list[str] = list(body.images or [])
                for data_url in image_data_urls:
                    try:
                        web_url = save_chat_image(body.conversation_id, data_url)
                        image_web_urls.append(web_url)
                    except ValueError as e:
                        yield _sse_bytes(
                            {"type": "error", "content": f"附图无法处理：{e}"}
                        )
                        return
                content_for_db = body.message
                if image_web_urls:
                    content_for_db = (
                        body.message.rstrip()
                        + "\n\n"
                        + "\n".join(f"![image]({u})" for u in image_web_urls)
                    )

                user_msg = Message(
                    id=str(uuid.uuid4()),
                    conversation_id=body.conversation_id,
                    role="user",
                    content=content_for_db,
                )
                session.add(user_msg)
                conv.updated_at = datetime.now(timezone.utc)
                await session.commit()

                new_title = await _maybe_autotitle_conversation(
                    session, conv, body.message
                )
                if new_title:
                    yield _sse_bytes(
                        {"type": "conversation_title", "content": new_title}
                    )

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

                    # 把 agent_loop 迭代放进 try/finally：
                    # 客户端中途断开导致 CancelledError 时，
                    # finally 块仍会把已累积的 token 落库，避免对话"凭空消失"。
                    # 注意：finalize_partial 内部用一个新的独立 session，避免污染主 session
                    # 在 cancel 路径下让 connection 没法归还到 pool（GC 强制回收警告）。
                    async def _finalize_partial() -> None:
                        try:
                            text = "".join(chunks).strip()
                            if not text:
                                async with AsyncSessionLocal() as sf:
                                    rs = await sf.execute(
                                        select(ChatAgentEvent)
                                        .where(ChatAgentEvent.assistant_message_id == assistant_id)
                                        .where(ChatAgentEvent.event_type == AgentEventType.tool_result)
                                        .order_by(ChatAgentEvent.created_at.asc())
                                    )
                                    done = list(rs.scalars().all())
                                if done:
                                    lines = [
                                        f"- {e.title}：{(e.status if hasattr(e,'status') else 'success')}"
                                        for e in done[:12]
                                    ]
                                    text = (
                                        "（本轮回复中途中断或模型未给出最终文字。"
                                        "已完成的工具操作：\n" + "\n".join(lines) +
                                        "\n\n请重新提问或换个表述。）"
                                    )
                                else:
                                    text = "（未生成回复内容；可重试或换个表述）"
                            # 用独立 session 落库，原 session 在 cancel 路径下可能已不可用
                            async with AsyncSessionLocal() as sf:
                                msg = await sf.get(Message, assistant_id)
                                if msg is not None:
                                    msg.content = text
                                cv = await sf.get(Conversation, body.conversation_id)
                                if cv is not None:
                                    cv.updated_at = datetime.now(timezone.utc)
                                await sf.commit()
                        except Exception as fe:
                            logger.warning("[chat_stream] partial save failed: %s", fe)

                    try:
                      _agen = run_agent_loop(
                        session,
                        conversation_id=body.conversation_id,
                        assistant_message_id=assistant_id,
                        user_message=body.message,
                        literature_sources=literature_sources,
                        background_tasks=background_tasks,
                        deep=(mode == "agent"),
                        image_data_urls=image_data_urls,
                      )
                      async for ev in _iter_with_heartbeat(_agen, interval=20.0):
                        if ev is _HEARTBEAT_SENTINEL:
                            # 子 LLM / 慢工具静默期，喷一行 SSE 注释让 nginx 不切连接
                            yield _SSE_KEEPALIVE
                            continue
                        if ev.type == "tool_call" and isinstance(ev.content, dict):
                            payload = ev.content
                            yield _sse_bytes({"type": "tool_call", "content": payload})
                            # 用独立 session 落库：心跳模式下 producer 协程同时在用主 session
                            # 跑 agent_loop，并发触发 "Session is already flushing"。
                            async with AsyncSessionLocal() as _sf:
                                await _add_agent_event(
                                    _sf,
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
                            async with AsyncSessionLocal() as _sf:
                                await _add_agent_event(
                                    _sf,
                                    body.conversation_id,
                                    assistant_id,
                                    AgentEventType.tool_result,
                                    str(payload.get("title") or "工具结果"),
                                    st,
                                    payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
                                )
                        elif ev.type == "retry" and isinstance(ev.content, dict):
                            # 工具内外部调用正在退避重试——实时流给前端，避免误以为卡死。
                            # 瞬态事件，不落库（最终 tool_result 才落库）。
                            yield _sse_bytes({"type": "retry", "content": ev.content})
                        elif ev.type == "skill_match" and isinstance(ev.content, dict):
                            yield _sse_bytes({"type": "skill_match", "content": ev.content})
                        elif ev.type == "thinking" and isinstance(ev.content, dict):
                            # Agent 调工具前的简短思考；展示给用户做可解释性
                            yield _sse_bytes({"type": "thinking", "content": ev.content})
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
                    finally:
                        # 兜底：正常完成路径已 commit；这里只对断流/异常路径生效。
                        # asyncio.shield 避免 CancelledError 在 finalize 的 await 处再次中断，
                        # 否则 SQLAlchemy connection 拿不回 pool（GC 警告 + 连接泄漏）。
                        if not asst.content:
                            try:
                                import asyncio as _asyncio
                                await _asyncio.shield(_finalize_partial())
                            except Exception as fe:
                                logger.warning("[chat_stream] shielded finalize failed: %s", fe)

                else:
                    msg = (
                        "当前对话需使用 Agent 多步模式。请在 backend/.env 设置 "
                        "CHAT_USE_AGENT_LOOP=true，并使用 Ask 或 Agent 模式；"
                        "外搜、RAG、下载等请通过对话由 Agent 工具链执行。"
                    )
                    yield _sse_bytes({"type": "error", "content": msg})
                    return
            except Exception as e:
                yield _sse_bytes({"type": "error", "content": str(e)})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        background=background_tasks,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
