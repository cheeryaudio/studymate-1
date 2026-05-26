# Long-term agent memory: CRUD endpoints for the front-end management page.
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.memory_store import (
    delete_memory,
    list_memories,
    pin_memory,
    save_memory,
    search_memories,
)
from app.database import get_db
from app.models.agent_memory import AgentMemory, MemoryKind

router = APIRouter()


class MemoryOut(BaseModel):
    id: str
    kind: str
    content: str
    tags: list[str] = []
    pinned: bool = False
    confidence: float = 0.8
    source_conversation_id: Optional[str] = None
    vectorized: bool = False
    last_used_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


def _to_out(m: AgentMemory) -> MemoryOut:
    return MemoryOut(
        id=m.id,
        kind=m.kind.value,
        content=m.content,
        tags=list(m.tags or []),
        pinned=bool(m.pinned),
        confidence=float(m.confidence or 0.0),
        source_conversation_id=m.source_conversation_id,
        vectorized=bool(m.vector_id),
        last_used_at=m.last_used_at,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


class MemoryListResponse(BaseModel):
    items: list[MemoryOut]
    total: int


class MemoryCreateBody(BaseModel):
    content: str
    kind: Literal["fact", "preference", "goal", "note"] = "note"
    tags: list[str] = Field(default_factory=list)
    pinned: bool = False
    confidence: float = 0.8


class MemoryUpdateBody(BaseModel):
    content: Optional[str] = None
    kind: Optional[Literal["fact", "preference", "goal", "note"]] = None
    tags: Optional[list[str]] = None
    pinned: Optional[bool] = None
    confidence: Optional[float] = None


@router.get("", response_model=MemoryListResponse)
async def list_memory_items(
    kind: Optional[Literal["fact", "preference", "goal", "note"]] = Query(None),
    pinned_only: bool = Query(False),
    search: Optional[str] = Query(None, description="语义+关键词检索（可选）"),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> MemoryListResponse:
    """列出长期记忆，可按 kind / pinned / 文本检索过滤。"""
    if search and search.strip():
        hits = await search_memories(
            session,
            query=search,
            kind=kind,
            limit=limit,
            min_score=0.0,
        )
        items = [_to_out(m) for m, _ in hits]
    else:
        rows = await list_memories(
            session, kind=kind, limit=limit, pinned_only=pinned_only
        )
        items = [_to_out(m) for m in rows]
    return MemoryListResponse(items=items, total=len(items))


@router.post("", response_model=MemoryOut, status_code=201)
async def create_memory(
    body: MemoryCreateBody,
    session: AsyncSession = Depends(get_db),
) -> MemoryOut:
    if not body.content.strip():
        raise HTTPException(status_code=400, detail="content 不能为空")
    try:
        mem = await save_memory(
            session,
            content=body.content,
            kind=body.kind,
            tags=body.tags,
            confidence=body.confidence,
            pinned=body.pinned,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _to_out(mem)


@router.get("/{memory_id}", response_model=MemoryOut)
async def get_memory(
    memory_id: str,
    session: AsyncSession = Depends(get_db),
) -> MemoryOut:
    mem = await session.get(AgentMemory, memory_id)
    if mem is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return _to_out(mem)


@router.patch("/{memory_id}", response_model=MemoryOut)
async def update_memory(
    memory_id: str,
    body: MemoryUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> MemoryOut:
    mem = await session.get(AgentMemory, memory_id)
    if mem is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    if body.content is not None:
        c = body.content.strip()
        if not c:
            raise HTTPException(status_code=400, detail="content 不能为空")
        mem.content = c
    if body.kind is not None:
        try:
            mem.kind = MemoryKind(body.kind)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
    if body.tags is not None:
        mem.tags = list(body.tags)
    if body.pinned is not None:
        mem.pinned = bool(body.pinned)
    if body.confidence is not None:
        mem.confidence = max(0.0, min(1.0, float(body.confidence)))
    await session.commit()
    await session.refresh(mem)
    return _to_out(mem)


@router.post("/{memory_id}/pin", response_model=MemoryOut)
async def toggle_pin(
    memory_id: str,
    pinned: bool = Query(True),
    session: AsyncSession = Depends(get_db),
) -> MemoryOut:
    mem = await pin_memory(session, memory_id, pinned)
    if mem is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return _to_out(mem)


@router.delete("/{memory_id}", status_code=204)
async def delete_memory_item(
    memory_id: str,
    session: AsyncSession = Depends(get_db),
) -> None:
    mem = await delete_memory(session, memory_id)
    if mem is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return None
