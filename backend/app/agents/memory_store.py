# Agent long-term memory: persistent facts/preferences/goals + Qdrant semantic recall.
#
# Designed so the system degrades gracefully when EMBED is not configured:
# - save_memory still writes the row to SQLite (vector_id stays None)
# - search_memories falls back to keyword scan on `content`
# - load_pinned_memories never depends on Qdrant
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.agent_memory import AgentMemory, MemoryKind
from app.providers.registry import get_embed_provider
from app.utils.logger import get_logger

logger = get_logger(__name__)


# ---------- Qdrant helpers (memory-specific; not coupled to paper VectorStore) ----------

_memory_client: AsyncQdrantClient | None = None
# 集合 ready 缓存按集合名分桶，避免切换 embed model 后误判
_memory_collections_ready: set[str] = set()


def _client() -> AsyncQdrantClient:
    global _memory_client
    if _memory_client is None:
        _memory_client = AsyncQdrantClient(url=get_settings().QDRANT_URL)
    return _memory_client


def _current_memory_collection() -> str:
    from app.rag.collection_names import current_memory_collection

    return current_memory_collection()


async def _ensure_memory_collection(vector_size: int) -> None:
    name = _current_memory_collection()
    if name in _memory_collections_ready:
        return
    cols = await _client().get_collections()
    if name not in {c.name for c in cols.collections}:
        await _client().create_collection(
            collection_name=name,
            vectors_config=qm.VectorParams(
                size=vector_size, distance=qm.Distance.COSINE
            ),
        )
        logger.info("已创建 Qdrant memory collection: %s (dim=%s)", name, vector_size)
    _memory_collections_ready.add(name)


async def _embed_or_none(text: str) -> list[float] | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        vecs = await get_embed_provider().embed([text])
    except Exception as e:
        logger.warning("memory embed 失败，降级到无向量存储: %s", e)
        return None
    if not vecs or not vecs[0]:
        return None
    return list(vecs[0])


async def _upsert_vector(
    memory_id: str, content: str, payload: dict[str, Any]
) -> str | None:
    vec = await _embed_or_none(content)
    if vec is None:
        return None
    await _ensure_memory_collection(len(vec))
    # Qdrant point ID must be uuid or int; we reuse memory_id (already uuid).
    await _client().upsert(
        collection_name=_current_memory_collection(),
        points=[qm.PointStruct(id=memory_id, vector=vec, payload=payload)],
    )
    return memory_id


async def _delete_vector(memory_id: str) -> None:
    try:
        await _client().delete(
            collection_name=_current_memory_collection(),
            points_selector=qm.PointIdsList(points=[memory_id]),
        )
    except Exception as e:
        logger.warning("memory 向量删除失败 id=%s: %s", memory_id, e)


async def _semantic_search(
    query: str,
    *,
    top_k: int,
    kind: MemoryKind | None,
    min_score: float,
) -> list[tuple[str, float]]:
    """返回 [(memory_id, score), ...]，按分数降序，已按 min_score 过滤。"""
    vec = await _embed_or_none(query)
    if vec is None:
        return []
    try:
        await _ensure_memory_collection(len(vec))
    except Exception as e:
        logger.warning("memory collection 准备失败: %s", e)
        return []

    flt: qm.Filter | None = None
    if kind is not None:
        flt = qm.Filter(
            must=[qm.FieldCondition(key="kind", match=qm.MatchValue(value=kind.value))]
        )

    try:
        resp = await _client().query_points(
            collection_name=_current_memory_collection(),
            query=vec,
            limit=max(1, top_k),
            query_filter=flt,
            score_threshold=min_score,
        )
        hits = resp.points
    except Exception as e:
        logger.warning("memory 向量检索失败: %s", e)
        return []
    return [(str(h.id), float(h.score)) for h in hits]


# ---------- Public API: save / search / list / delete / pin / load_pinned ----------


async def save_memory(
    session: AsyncSession,
    *,
    content: str,
    kind: MemoryKind | str = MemoryKind.note,
    tags: list[str] | None = None,
    source_conversation_id: str | None = None,
    confidence: float = 0.8,
    pinned: bool = False,
    extra: dict[str, Any] | None = None,
) -> AgentMemory:
    content = (content or "").strip()
    if not content:
        raise ValueError("memory content is empty")
    if isinstance(kind, str):
        try:
            kind = MemoryKind(kind)
        except ValueError as e:
            raise ValueError(
                f"未知 memory kind: {kind}。可选 fact|preference|goal|note"
            ) from e
    tags = list(tags or [])
    confidence = max(0.0, min(1.0, float(confidence)))

    mem = AgentMemory(
        id=str(uuid.uuid4()),
        kind=kind,
        content=content,
        tags=tags,
        source_conversation_id=source_conversation_id,
        confidence=confidence,
        pinned=bool(pinned),
        extra=dict(extra or {}),
    )
    session.add(mem)
    await session.commit()
    # 让所有 server_default / func.now() 列在内存中是真值；否则后面 await Qdrant 之后
    # 第一次访问 mem.updated_at 会触发 sync lazy load，在 async 上下文里抛 MissingGreenlet
    await session.refresh(mem)

    payload = {
        "memory_id": mem.id,
        "kind": kind.value,
        "tags": tags,
        "pinned": bool(pinned),
        "confidence": confidence,
    }
    vid = await _upsert_vector(mem.id, content, payload)
    if vid:
        mem.vector_id = vid
        await session.commit()
        await session.refresh(mem)
    return mem


async def search_memories(
    session: AsyncSession,
    *,
    query: str,
    kind: MemoryKind | str | None = None,
    limit: int = 5,
    min_score: float | None = None,
) -> list[tuple[AgentMemory, float]]:
    """语义检索 + 关键词降级。返回 [(memory, score)]，按 score 降序。

    score 含义：
      - 语义命中：cosine similarity 0-1
      - 关键词降级：固定 0.5（占位）
    """
    if isinstance(kind, str):
        try:
            kind = MemoryKind(kind)
        except ValueError:
            kind = None

    settings = get_settings()
    min_s = (
        float(min_score)
        if min_score is not None
        else float(settings.AGENT_MEMORY_INJECT_MIN_SCORE)
    )
    top_k = max(1, int(limit))

    hits = await _semantic_search(query, top_k=top_k, kind=kind, min_score=min_s)
    if hits:
        id_to_score = {mid: sc for mid, sc in hits}
        rs = await session.execute(
            select(AgentMemory).where(AgentMemory.id.in_(list(id_to_score.keys())))
        )
        rows = list(rs.scalars().all())
        rows.sort(key=lambda m: id_to_score.get(m.id, 0.0), reverse=True)
        return [(m, id_to_score.get(m.id, 0.0)) for m in rows]

    # fallback: keyword scan on content/tags
    q = (query or "").strip()
    if not q:
        return []
    stmt = select(AgentMemory).where(AgentMemory.content.ilike(f"%{q}%"))
    if kind is not None:
        stmt = stmt.where(AgentMemory.kind == kind)
    stmt = stmt.order_by(AgentMemory.updated_at.desc()).limit(top_k)
    rs = await session.execute(stmt)
    return [(m, 0.5) for m in rs.scalars().all()]


async def list_memories(
    session: AsyncSession,
    *,
    kind: MemoryKind | str | None = None,
    limit: int = 30,
    pinned_only: bool = False,
) -> list[AgentMemory]:
    if isinstance(kind, str):
        try:
            kind = MemoryKind(kind)
        except ValueError:
            kind = None
    stmt = select(AgentMemory)
    if kind is not None:
        stmt = stmt.where(AgentMemory.kind == kind)
    if pinned_only:
        # SQLAlchemy 需要显式比较生成 SQL；写成 `if AgentMemory.pinned` 会退化成真值判断
        stmt = stmt.where(AgentMemory.pinned == True)  # noqa: E712
    stmt = stmt.order_by(AgentMemory.updated_at.desc()).limit(max(1, int(limit)))
    rs = await session.execute(stmt)
    return list(rs.scalars().all())


async def delete_memory(session: AsyncSession, memory_id: str) -> AgentMemory | None:
    mem = await session.get(AgentMemory, memory_id)
    if mem is None:
        return None
    if mem.vector_id:
        await _delete_vector(mem.vector_id)
    await session.delete(mem)
    await session.commit()
    return mem


async def pin_memory(
    session: AsyncSession, memory_id: str, pinned: bool
) -> AgentMemory | None:
    mem = await session.get(AgentMemory, memory_id)
    if mem is None:
        return None
    mem.pinned = bool(pinned)
    await session.commit()
    return mem


async def load_pinned_memories(
    session: AsyncSession, *, limit: int = 20
) -> list[AgentMemory]:
    return await list_memories(session, pinned_only=True, limit=limit)


async def mark_memories_used(session: AsyncSession, memory_ids: list[str]) -> None:
    if not memory_ids:
        return
    now = datetime.now(UTC)
    rs = await session.execute(
        select(AgentMemory).where(AgentMemory.id.in_(memory_ids))
    )
    for m in rs.scalars().all():
        m.last_used_at = now
    await session.commit()


# ---------- Prompt formatting ----------


def format_memory_block(
    pinned: list[AgentMemory],
    recalled: list[tuple[AgentMemory, float]],
) -> str:
    """生成注入到 system prompt 的"长期记忆"段。空时返回空字符串。"""
    sections: list[str] = []
    if pinned:
        lines = []
        for m in pinned[:10]:
            tag = f"[{m.kind.value}]"
            tags_str = ", ".join(m.tags) if m.tags else ""
            tail = f"  tags=[{tags_str}]" if tags_str else ""
            lines.append(f"- {tag} {m.content}{tail} (id={m.id})")
        sections.append("【长期记忆 / 已固定】\n" + "\n".join(lines))

    if recalled:
        pinned_ids = {m.id for m in pinned}
        items = [(m, sc) for m, sc in recalled if m.id not in pinned_ids]
        if items:
            lines = []
            for m, sc in items[:10]:
                tag = f"[{m.kind.value}]"
                lines.append(f"- {tag} {m.content} (id={m.id}, similarity={sc:.2f})")
            sections.append(
                "【长期记忆 / 与当前话题相关】（仅供参考，准确性取决于历史记忆质量）\n"
                + "\n".join(lines)
            )

    if not sections:
        return ""
    sections.append(
        "如长期记忆与当前事实冲突，以新对话信息为准；可用 forget_memory 提议清理过时记忆。"
    )
    return "\n\n".join(sections)


async def build_memory_block_for_turn(
    session: AsyncSession,
    *,
    user_message: str,
) -> tuple[str, list[str]]:
    """便捷接口：拉固定 + 检索后格式化为单一文本块。返回 (block, used_memory_ids)。"""
    settings = get_settings()
    pinned = await load_pinned_memories(session)
    recalled: list[tuple[AgentMemory, float]] = []
    if (user_message or "").strip():
        try:
            recalled = await search_memories(
                session,
                query=user_message,
                limit=int(settings.AGENT_MEMORY_INJECT_TOP_K),
                min_score=float(settings.AGENT_MEMORY_INJECT_MIN_SCORE),
            )
        except Exception as e:
            logger.warning("memory recall during turn failed: %s", e)
            recalled = []
    block = format_memory_block(pinned, recalled)
    used = [m.id for m in pinned] + [m.id for m, _ in recalled]
    return block, used


async def get_research_focus(
    session: AsyncSession,
    *,
    limit: int = 15,
) -> str:
    """汇总用户的研究方向语境（来自 goal / fact / 固定 preference 记忆）。

    返回适合塞进 LLM prompt 的多行文本；用户未记录任何方向时返回空串。
    打分流程拿这个串去问 LLM "这篇跟用户方向多相关"；空串时跳过相关性判断。
    """
    stmt = (
        select(AgentMemory)
        .where(
            (AgentMemory.kind == MemoryKind.goal)
            | (AgentMemory.kind == MemoryKind.fact)
            | (
                (AgentMemory.kind == MemoryKind.preference)
                & (AgentMemory.pinned == True)  # noqa: E712 (SQLAlchemy 列比较)
            )
        )
        .order_by(AgentMemory.pinned.desc(), AgentMemory.updated_at.desc())
        .limit(max(1, int(limit)))
    )
    rs = await session.execute(stmt)
    rows = list(rs.scalars().all())
    if not rows:
        return ""
    lines: list[str] = []
    for m in rows:
        tag = f"[{m.kind.value}]"
        pin = " 📌" if m.pinned else ""
        lines.append(f"- {tag}{pin} {m.content}")
    return "\n".join(lines)
