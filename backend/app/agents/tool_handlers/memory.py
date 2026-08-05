# Agent tool implementations grouped by domain.
from __future__ import annotations

from typing import Any

from app.agents.tool_runtime import AgentContext, ToolResult
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


async def _tool_remember(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import save_memory
    from app.models.agent_memory import MemoryKind

    content = str(args.get("content") or "").strip()
    if not content:
        return ToolResult(False, "content 不能为空。", {"error": "empty_content"})
    kind = str(args.get("kind") or "note").strip().lower()
    try:
        MemoryKind(kind)
    except ValueError:
        return ToolResult(
            False,
            f"未知 kind：{kind}。可选 fact|preference|goal|note。",
            {"error": "bad_kind"},
        )
    raw_tags = args.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    try:
        confidence = float(args.get("confidence", 0.8))
    except (TypeError, ValueError):
        confidence = 0.8
    pinned = bool(args.get("pinned"))

    try:
        mem = await save_memory(
            ctx.session,
            content=content,
            kind=kind,
            tags=tags,
            source_conversation_id=ctx.conversation_id,
            confidence=confidence,
            pinned=pinned,
        )
    except Exception as e:
        return ToolResult(False, f"写入记忆失败：{e}", {"error": str(e)})

    vec_note = "（已向量化）" if mem.vector_id else "（未向量化，Embedding 可能未配置）"
    pin_note = "，已固定" if mem.pinned else ""
    return ToolResult(
        True,
        f"已记住 [{mem.kind.value}] {mem.content[:60]}{pin_note}{vec_note}。id={mem.id}",
        {
            "memory_id": mem.id,
            "kind": mem.kind.value,
            "content": mem.content,
            "tags": list(mem.tags or []),
            "pinned": mem.pinned,
            "vectorized": bool(mem.vector_id),
        },
    )


async def _tool_recall(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import mark_memories_used, search_memories

    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult(False, "query 不能为空。", {"error": "empty_query"})
    kind = args.get("kind")
    limit = max(1, min(int(args.get("limit") or 5), 20))
    min_score = args.get("min_score")
    try:
        hits = await search_memories(
            ctx.session,
            query=query,
            kind=kind,
            limit=limit,
            min_score=float(min_score) if min_score is not None else None,
        )
    except Exception as e:
        return ToolResult(False, f"检索记忆失败：{e}", {"error": str(e)})

    if not hits:
        return ToolResult(
            True,
            f"未检索到与「{query}」相关的长期记忆。",
            {"query": query, "memories": []},
        )

    items = [
        {
            "memory_id": m.id,
            "kind": m.kind.value,
            "content": m.content,
            "tags": list(m.tags or []),
            "score": round(sc, 3),
            "pinned": m.pinned,
        }
        for m, sc in hits
    ]
    await mark_memories_used(ctx.session, [m.id for m, _ in hits])
    return ToolResult(
        True,
        f"召回 {len(items)} 条记忆。",
        {"query": query, "memories": items},
    )


async def _tool_list_memories(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import list_memories

    kind = args.get("kind")
    limit = max(1, min(int(args.get("limit") or 30), 100))
    pinned_only = bool(args.get("pinned_only"))
    rows = await list_memories(
        ctx.session, kind=kind, limit=limit, pinned_only=pinned_only
    )
    items = [
        {
            "memory_id": m.id,
            "kind": m.kind.value,
            "content": m.content[:300],
            "tags": list(m.tags or []),
            "pinned": m.pinned,
            "confidence": m.confidence,
            "updated_at": m.updated_at.isoformat() if m.updated_at else None,
        }
        for m in rows
    ]
    return ToolResult(
        True,
        f"共 {len(items)} 条长期记忆"
        + (" (仅固定)" if pinned_only else "")
        + (f" / kind={kind}" if kind else "")
        + "。",
        {"memories": items},
    )


async def _tool_forget_memory(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import delete_memory

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除长期记忆不可恢复。请先告知用户具体内容（用 list_memories 或 recall 列出），用户明确同意后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    mid = str(args.get("memory_id") or "").strip()
    if not mid:
        return ToolResult(False, "缺少 memory_id。", {"error": "missing_memory_id"})
    mem = await delete_memory(ctx.session, mid)
    if mem is None:
        return ToolResult(False, f"记忆不存在：{mid}", {"memory_id": mid})
    return ToolResult(
        True,
        f"已删除记忆 [{mem.kind.value}] {mem.content[:60]}。",
        {"memory_id": mid, "kind": mem.kind.value, "content": mem.content},
    )


async def _tool_pin_memory(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import pin_memory

    mid = str(args.get("memory_id") or "").strip()
    if not mid:
        return ToolResult(False, "缺少 memory_id。", {"error": "missing_memory_id"})
    pinned = bool(args.get("pinned"))
    mem = await pin_memory(ctx.session, mid, pinned)
    if mem is None:
        return ToolResult(False, f"记忆不存在：{mid}", {"memory_id": mid})
    return ToolResult(
        True,
        f"记忆 {mid} 已{'固定' if pinned else '取消固定'}。",
        {"memory_id": mid, "pinned": mem.pinned},
    )


async def _tool_update_memory(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import _delete_vector, _upsert_vector
    from app.models.agent_memory import AgentMemory, MemoryKind

    mid = str(args.get("memory_id") or "").strip()
    if not mid:
        return ToolResult(False, "缺少 memory_id。", {"error": "missing_memory_id"})
    mem = await ctx.session.get(AgentMemory, mid)
    if mem is None:
        return ToolResult(False, f"记忆不存在：{mid}", {"error": "no_memory"})

    changed_content = False
    if "content" in args and args.get("content") is not None:
        c = str(args["content"]).strip()
        if not c:
            return ToolResult(False, "content 不能为空。", {"error": "empty_content"})
        if c != mem.content:
            mem.content = c
            changed_content = True

    if "kind" in args and args.get("kind") is not None:
        k = str(args["kind"]).strip().lower()
        try:
            mem.kind = MemoryKind(k)
        except ValueError:
            return ToolResult(False, f"未知 kind：{k}", {"error": "bad_kind"})

    if "tags" in args and args.get("tags") is not None:
        raw = args["tags"]
        if isinstance(raw, str):
            raw = [raw]
        mem.tags = [str(x).strip() for x in raw if str(x).strip()]

    if "pinned" in args and args.get("pinned") is not None:
        mem.pinned = bool(args["pinned"])

    if "confidence" in args and args.get("confidence") is not None:
        try:
            mem.confidence = max(0.0, min(1.0, float(args["confidence"])))
        except (TypeError, ValueError):
            pass

    await ctx.session.commit()

    # 内容改了 → 重做向量；保持 memory_id 不变，覆盖 Qdrant 点
    re_vectorized = False
    if changed_content:
        if mem.vector_id:
            try:
                await _delete_vector(mem.vector_id)
            except Exception:
                pass
        payload = {
            "memory_id": mem.id,
            "kind": mem.kind.value,
            "tags": list(mem.tags or []),
            "pinned": bool(mem.pinned),
            "confidence": float(mem.confidence or 0),
        }
        new_vid = await _upsert_vector(mem.id, mem.content, payload)
        if new_vid:
            mem.vector_id = new_vid
            re_vectorized = True
            await ctx.session.commit()

    return ToolResult(
        True,
        f"已更新记忆 {mid}" + ("（content 变了，已重做向量）" if re_vectorized else ""),
        {
            "memory_id": mid,
            "content_changed": changed_content,
            "re_vectorized": re_vectorized,
            "current": {
                "kind": mem.kind.value,
                "content": mem.content,
                "tags": list(mem.tags or []),
                "pinned": mem.pinned,
                "confidence": mem.confidence,
            },
        },
    )


HANDLERS: dict[str, Any] = {
    "update_memory": _tool_update_memory,
    "remember": _tool_remember,
    "recall": _tool_recall,
    "list_memories": _tool_list_memories,
    "forget_memory": _tool_forget_memory,
    "pin_memory": _tool_pin_memory,
}
