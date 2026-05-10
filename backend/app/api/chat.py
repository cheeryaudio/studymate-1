# 对话与会话管理：持久化消息与基于 LLM 的 SSE 流式回复。

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.orchestrator import Orchestrator
from app.config import get_settings, llm_is_ready
from app.database import AsyncSessionLocal, get_db
from app.models.conversation import Conversation, Message
from app.providers import ProviderError, get_llm_provider
from app.rag.retriever import Retriever
from app.schemas.chat import (
    ChatStreamBody,
    ConversationListResponse,
    ConversationListItem,
    CreateConversationBody,
    CreateConversationResponse,
    MessageOut,
    MessagesListResponse,
    UpdateConversationBody,
)

router = APIRouter()

_MODE_SYSTEM = {
    "chat": None,
    "search": "当前为文献检索模式：协助用户澄清检索词与筛选条件（自动检索由独立任务执行）。",
    "analyze": "当前为文献分析模式：基于用户已拥有的文献与摘要回答问题。",
}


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
    return MessagesListResponse(
        items=[
            MessageOut(
                id=m.id,
                conversation_id=m.conversation_id,
                role=m.role,
                content=m.content,
                created_at=m.created_at,
            )
            for m in rows
        ]
    )


@router.post("/stream")
async def chat_stream(body: ChatStreamBody) -> StreamingResponse:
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

                mode = body.mode or "chat"
                chunks: list[str] = []

                if mode == "search":
                    prog = "🔍 正在搜索文献...\n"
                    chunks.append(prog)
                    yield _sse_bytes({"type": "token", "content": prog})
                    async with AsyncSessionLocal() as s2:
                        orch = Orchestrator(s2)
                        stats = await orch.dispatch_search(body.message, ["arxiv"], 5)
                    found = int(stats.get("found") or 0)
                    pending = int(stats.get("pending_review") or 0)
                    tail = f"找到 {found} 篇，{pending} 篇进入待定区\n"
                    chunks.append(tail)
                    yield _sse_bytes({"type": "token", "content": tail})
                else:
                    stmt = (
                        select(Message)
                        .where(Message.conversation_id == body.conversation_id)
                        .order_by(Message.created_at.desc())
                        .limit(10)
                    )
                    hist_result = await session.execute(stmt)
                    history = list(reversed(list(hist_result.scalars().all())))

                    openai_msgs: list[dict[str, str]] = []
                    chat_rag_sources: list[dict] = []

                    if mode == "chat":
                        retriever_c = Retriever()
                        ctx_c, rows_c = await retriever_c.retrieve_with_context(
                            body.message, top_k=4
                        )
                        chat_rag_sources = list(rows_c)
                        if ctx_c.strip():
                            openai_msgs.append(
                                {
                                    "role": "system",
                                    "content": (
                                        "以下是从文献库检索到的相关内容，请优先参考：\n\n"
                                        f"{ctx_c}\n\n"
                                        "如果以上内容与问题无关，忽略即可。"
                                    ),
                                }
                            )

                    if mode == "analyze":
                        retriever_a = Retriever()
                        ctx_a, _rows_a = await retriever_a.retrieve_with_context(
                            body.message, top_k=8
                        )
                        if ctx_a.strip():
                            openai_msgs.append(
                                {
                                    "role": "system",
                                    "content": (
                                        "以下为知识库向量检索到的相关片段，请优先依据这些内容回答用户；"
                                        "若片段不足以回答，可说明并给出合理推断。\n\n"
                                        f"{ctx_a}"
                                    ),
                                }
                            )

                    sys_text = _MODE_SYSTEM.get(mode)
                    if sys_text:
                        openai_msgs.append({"role": "system", "content": sys_text})
                    for m in history:
                        if m.role not in ("user", "assistant", "system"):
                            continue
                        openai_msgs.append({"role": m.role, "content": m.content})

                    if not _llm_configured():
                        hint = (
                            "当前 LLM 未就绪：云厂商需配置 API Key；Ollama 需配置 Base URL（Key 可留空）。"
                            "若在 Docker 内访问宿主机 Ollama，请使用 http://host.docker.internal:11434/v1 而非 localhost。"
                        )
                        chunks.append(hint)
                        yield _sse_bytes({"type": "token", "content": hint})
                        if mode == "chat" and chat_rag_sources:
                            yield _sse_bytes(
                                {"type": "sources", "content": chat_rag_sources}
                            )
                    else:
                        try:
                            llm = get_llm_provider()
                            async for token in llm.chat_stream(openai_msgs):
                                chunks.append(token)
                                yield _sse_bytes({"type": "token", "content": token})
                        except ProviderError as e:
                            yield _sse_bytes({"type": "error", "content": str(e)})
                            return
                        except Exception as e:
                            yield _sse_bytes({"type": "error", "content": str(e)})
                            return

                        if mode == "chat" and chat_rag_sources:
                            yield _sse_bytes(
                                {"type": "sources", "content": chat_rag_sources}
                            )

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
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
