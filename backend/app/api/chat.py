# 对话与会话管理：持久化消息与基于 LLM 的 SSE 流式回复。

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.agent_loop import run_agent_loop
from app.agents.identity_loader import agent_identity_prompt
from app.agents.search_agent import SearchAgent
from app.agents.tool_registry import build_plan_steps, create_default_tool_registry
from app.agents.tool_router import ToolRouteDecision, resolve_tool
from app.auth import get_current_user
from app.chat.conversation_title import (
    generate_conversation_title,
    is_placeholder_conversation_title,
)
from app.config import get_settings, llm_is_ready
from app.database import AsyncSessionLocal, get_db
from app.models.agent_interaction import (
    AgentEventType,
    AgentPlanStatus,
    ChatAgentEvent,
    ChatAgentPlan,
)
from app.models.chat_candidate import (
    CandidateBatchStatus,
    CandidateItemStatus,
    ChatPaperBatch,
    ChatPaperCandidate,
)
from app.models.conversation import Conversation, Message
from app.models.paper import Paper, PaperStatus
from app.models.user import User
from app.rag.library_helpers import get_library_stats
from app.rag.paper_identity import expanded_search_limit
from app.schemas.chat import (
    AgentEventOut,
    AgentPlanOut,
    AgentTodoItemOut,
    ChatPaperBatchOut,
    ChatStreamBody,
    ConversationListItem,
    ConversationListResponse,
    CreateConversationBody,
    CreateConversationResponse,
    MessageOut,
    MessagesListResponse,
    UpdateConversationBody,
)
from app.services.candidates import (
    batch_out,
    create_candidate_batch,
    filter_papers_by_relevance,
    latest_pending_batch,
    looks_like_confirm_request,
    parse_search_request,
    queue_candidate_downloads,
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
    gs_on = bool(s.LITERATURE_GOOGLE_SCHOLAR_ENABLED) and bool(
        (s.SERPAPI_KEY or "").strip()
    )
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
    conv.updated_at = datetime.now(UTC)
    await session.commit()
    return title


def _sse_bytes(payload: dict) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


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
        except BaseException as e:
            await queue.put(("err", e))
        finally:
            await queue.put(("end", _END))

    task = asyncio.create_task(_producer())
    try:
        while True:
            try:
                kind, val = await asyncio.wait_for(queue.get(), timeout=interval)
            except TimeoutError:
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
            except BaseException:
                pass


def _conversation_list_item(
    conv: Conversation, message_count: int
) -> ConversationListItem:
    return ConversationListItem(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        message_count=int(message_count),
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
                detail=(
                    str(raw.get("detail")) if raw.get("detail") is not None else None
                ),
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
        event_type=(
            event.event_type.value
            if hasattr(event.event_type, "value")
            else str(event.event_type)
        ),
        title=event.title,
        status=event.status,
        payload=event.payload or {},
        created_at=event.created_at,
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
        candidate_batch=await batch_out(session, batch) if batch else None,
        agent_plan=_plan_out(plan) if plan else None,
        agent_events=[_event_out(event) for event in events],
    )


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

    parsed_query, parsed_max = await parse_search_request(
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
        kept, rejected = await filter_papers_by_relevance(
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

    return await create_candidate_batch(
        session,
        conversation_id,
        assistant_message_id,
        parsed_query,
        papers,
        limit=parsed_max,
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
        select(
            Message.conversation_id.label("conv_id"), func.count(Message.id).label("mc")
        )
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
    conv.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(conv)
    mc = await session.scalar(
        select(func.count())
        .select_from(Message)
        .where(Message.conversation_id == conv_id)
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


@router.get("/conversations/{conv_id}/task")
async def get_conversation_task(
    conv_id: str,
    session: AsyncSession = Depends(get_db),
) -> dict:
    """这轮对话对应的「研究任务」摘要；还没升格时返回 {"task": null}。

    对话页顶部那条任务栏用它——让用户看见这次对话已经攒下了什么
    （多少篇论文、几份草稿），而不是每次回来都面对一个空输入框。
    """
    from app.services.research_task import (
        get_workspace_for_conversation,
        summarize_task,
    )

    conv = await session.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    ws = await get_workspace_for_conversation(session, conv_id)
    if ws is None:
        return {"task": None}
    return {"task": await summarize_task(session, ws)}


@router.post("/conversations/{conv_id}/task")
async def promote_conversation_to_task(
    conv_id: str,
    session: AsyncSession = Depends(get_db),
) -> dict:
    """手动把当前对话升格成研究任务（自动升格之外的显式入口）。"""
    from app.services.research_task import (
        ensure_workspace_for_conversation,
        summarize_task,
    )

    ws = await ensure_workspace_for_conversation(session, conv_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"task": await summarize_task(session, ws)}


@router.post(
    "/candidate-batches/{batch_id}/items/{paper_id}/cancel",
    response_model=ChatPaperBatchOut,
)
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
    return await batch_out(session, batch)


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
        return await batch_out(session, batch)
    await queue_candidate_downloads(session, batch, background_tasks)
    return await batch_out(session, batch)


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
                conv.updated_at = datetime.now(UTC)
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

                pending_batch = await latest_pending_batch(
                    session, body.conversation_id
                )
                if pending_batch and looks_like_confirm_request(body.message):
                    queued = await queue_candidate_downloads(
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
                    assistant_text = (
                        "我先把需求拆成可执行计划，请确认后我再继续执行安全步骤。"
                    )
                    chunks.append(assistant_text)
                    yield _sse_bytes({"type": "token", "content": assistant_text})
                    asst = Message(
                        id=str(uuid.uuid4()),
                        conversation_id=body.conversation_id,
                        role="assistant",
                        content=assistant_text,
                    )
                    session.add(asst)
                    conv.updated_at = datetime.now(UTC)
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
                    yield _sse_bytes(
                        {
                            "type": "agent_plan",
                            "content": _plan_out(plan).model_dump(mode="json"),
                        }
                    )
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
                    conv.updated_at = datetime.now(UTC)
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
                                        .where(
                                            ChatAgentEvent.assistant_message_id
                                            == assistant_id
                                        )
                                        .where(
                                            ChatAgentEvent.event_type
                                            == AgentEventType.tool_result
                                        )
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
                                        "已完成的工具操作：\n"
                                        + "\n".join(lines)
                                        + "\n\n请重新提问或换个表述。）"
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
                                    cv.updated_at = datetime.now(UTC)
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
                                yield _sse_bytes(
                                    {"type": "tool_call", "content": payload}
                                )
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
                                        (
                                            payload.get("payload")
                                            if isinstance(payload.get("payload"), dict)
                                            else {}
                                        ),
                                    )
                            elif ev.type == "tool_result" and isinstance(
                                ev.content, dict
                            ):
                                payload = ev.content
                                yield _sse_bytes(
                                    {"type": "tool_result", "content": payload}
                                )
                                st = str(payload.get("status") or "success")
                                async with AsyncSessionLocal() as _sf:
                                    await _add_agent_event(
                                        _sf,
                                        body.conversation_id,
                                        assistant_id,
                                        AgentEventType.tool_result,
                                        str(payload.get("title") or "工具结果"),
                                        st,
                                        (
                                            payload.get("payload")
                                            if isinstance(payload.get("payload"), dict)
                                            else {}
                                        ),
                                    )
                            elif ev.type == "retry" and isinstance(ev.content, dict):
                                # 工具内外部调用正在退避重试——实时流给前端，避免误以为卡死。
                                # 瞬态事件，不落库（最终 tool_result 才落库）。
                                yield _sse_bytes(
                                    {"type": "retry", "content": ev.content}
                                )
                            elif ev.type == "skill_match" and isinstance(
                                ev.content, dict
                            ):
                                yield _sse_bytes(
                                    {"type": "skill_match", "content": ev.content}
                                )
                            elif ev.type == "thinking" and isinstance(ev.content, dict):
                                # Agent 调工具前的简短思考；展示给用户做可解释性
                                yield _sse_bytes(
                                    {"type": "thinking", "content": ev.content}
                                )
                            elif ev.type in ("rag_meta", "sources", "paper_candidates"):
                                yield _sse_bytes(
                                    {"type": ev.type, "content": ev.content}
                                )
                            elif ev.type == "token" and ev.content:
                                chunks.append(str(ev.content))
                                yield _sse_bytes(
                                    {"type": "token", "content": ev.content}
                                )
                            elif ev.type == "error":
                                yield _sse_bytes(
                                    {"type": "error", "content": str(ev.content)}
                                )
                                return
                            elif ev.type == "done":
                                pass

                        assistant_text = "".join(chunks)
                        asst.content = assistant_text
                        conv.updated_at = datetime.now(UTC)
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
                                logger.warning(
                                    "[chat_stream] shielded finalize failed: %s", fe
                                )

                else:
                    msg = (
                        "当前对话需使用 Agent 多步模式。请在 backend/.env 设置 "
                        "CHAT_USE_AGENT_LOOP=true，并使用 Ask 或 Agent 模式；"
                        "外搜、RAG、下载等请通过对话由 Agent 工具链执行。"
                    )
                    yield _sse_bytes({"type": "error", "content": msg})
                    return
            except Exception:
                # 流已开始（200 已发头），绕过 ErrorHandlingMiddleware，raw str(e) 会把
                # 内部路径/SQL 直吐客户端。这里只给客户端一句通用错误，真错落服务端日志。
                logger.exception("[chat_stream] event_gen 未捕获异常")
                yield _sse_bytes(
                    {
                        "type": "error",
                        "content": "服务端处理出错，请重试；若持续请查看后端日志。",
                    }
                )

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        background=background_tasks,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
