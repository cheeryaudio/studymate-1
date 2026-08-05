# Agent tool implementations grouped by domain.
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.agents.tool_runtime import AgentContext, ToolResult
from app.agents.tool_support import _fire_and_forget
from app.models.task import AgentTask, TaskStatus, TaskType
from app.queue import (
    enqueue_download,
    enqueue_graph_task,
    enqueue_vectorize_task,
)
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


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


async def _tool_list_conversations(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import func as _func

    from app.models.conversation import Conversation, Message

    limit = max(1, min(int(args.get("limit") or 30), 100))
    msg_count_sq = (
        select(
            Message.conversation_id.label("conv_id"),
            _func.count(Message.id).label("mc"),
        )
        .group_by(Message.conversation_id)
        .subquery()
    )
    stmt = (
        select(Conversation, _func.coalesce(msg_count_sq.c.mc, 0).label("mc"))
        .outerjoin(msg_count_sq, Conversation.id == msg_count_sq.c.conv_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    items: list[dict[str, Any]] = []
    for conv, mc in rs.all():
        items.append(
            {
                "conversation_id": conv.id,
                "title": conv.title,
                "message_count": int(mc or 0),
                "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
            }
        )
    return ToolResult(True, f"共 {len(items)} 个会话。", {"conversations": items})


async def _tool_get_conversation_messages(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.conversation import Conversation, Message

    conv_id = str(args.get("conversation_id") or "").strip()
    if not conv_id:
        return ToolResult(
            False, "缺少 conversation_id。", {"error": "missing_conversation_id"}
        )
    conv = await ctx.session.get(Conversation, conv_id)
    if conv is None:
        return ToolResult(False, f"会话不存在：{conv_id}", {"conversation_id": conv_id})

    limit = max(1, min(int(args.get("limit") or 50), 200))
    stmt = (
        select(Message)
        .where(Message.conversation_id == conv_id)
        .order_by(Message.created_at.asc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    rows = list(rs.scalars().all())
    items = [
        {
            "role": m.role,
            "content": (m.content or "")[:2000],
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]
    return ToolResult(
        True,
        f"会话「{conv.title}」共 {len(items)} 条消息（最多 {limit}）。",
        {"conversation_id": conv_id, "title": conv.title, "messages": items},
    )


async def _tool_retry_task(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.tasks import (
        _background_analyze,
        _background_preprocess,
        _background_search,
    )

    tid = str(args.get("task_id") or "").strip()
    if not tid:
        return ToolResult(False, "缺少 task_id。", {"error": "missing_task_id"})
    task = await ctx.session.get(AgentTask, tid)
    if task is None:
        return ToolResult(False, f"任务不存在：{tid}", {"task_id": tid})
    if task.status != TaskStatus.failed:
        return ToolResult(
            False,
            f"仅 failed 任务可重试，当前 {task.status.value}。",
            {"task_id": tid, "status": task.status.value},
        )

    task.status = TaskStatus.pending
    task.error_message = None
    task.output_data = None
    task.started_at = None
    task.finished_at = None
    await ctx.session.commit()

    inp = task.input_data or {}
    if task.task_type == TaskType.search:
        _fire_and_forget(_background_search(task.id), label="_background_search")
    elif task.task_type == TaskType.download:
        await enqueue_download(task.id)
    elif task.task_type == TaskType.analyze:
        _fire_and_forget(_background_analyze(task.id), label="_background_analyze")
    elif task.task_type == TaskType.preprocess:
        _fire_and_forget(
            _background_preprocess(task.id), label="_background_preprocess"
        )
    elif task.task_type == TaskType.vectorize:
        pid = str(inp.get("paper_id") or task.related_paper_id or "")
        if not pid:
            return ToolResult(False, "向量化任务缺少 paper_id。", {"task_id": tid})
        await enqueue_vectorize_task(task.id, pid)
    elif task.task_type == TaskType.graph:

        pid = str(inp.get("paper_id") or task.related_paper_id or "")
        if not pid:
            return ToolResult(False, "图谱任务缺少 paper_id。", {"task_id": tid})
        await enqueue_graph_task(task.id, pid)
    else:
        return ToolResult(
            False,
            f"不支持重试的任务类型：{task.task_type.value}",
            {"task_id": tid},
        )

    return ToolResult(
        True,
        f"已重新入队任务 {tid}（{task.task_type.value}）。",
        {"task_id": tid, "task_type": task.task_type.value},
    )


async def _tool_cancel_task(ctx: AgentContext, args: dict) -> ToolResult:
    tid = str(args.get("task_id") or "").strip()
    if not tid:
        return ToolResult(False, "缺少 task_id。", {"error": "missing_task_id"})
    task = await ctx.session.get(AgentTask, tid)
    if task is None:
        return ToolResult(False, f"任务不存在：{tid}", {"task_id": tid})
    was_running = task.status == TaskStatus.running
    task_type = task.task_type.value
    await ctx.session.delete(task)
    await ctx.session.commit()
    note = (
        "（注意：运行中任务后台进程不会被中断，只是删除了记录）" if was_running else ""
    )
    return ToolResult(
        True,
        f"已删除任务记录 {tid}（{task_type}）。{note}",
        {"task_id": tid, "was_running": was_running},
    )


async def _tool_rename_conversation(ctx: AgentContext, args: dict) -> ToolResult:

    from app.models.conversation import Conversation

    conv_id = str(args.get("conversation_id") or "").strip()
    title = str(args.get("title") or "").strip()
    if not conv_id:
        return ToolResult(
            False, "缺少 conversation_id。", {"error": "missing_conversation_id"}
        )
    if not title:
        return ToolResult(False, "标题不能为空。", {"error": "empty_title"})
    conv = await ctx.session.get(Conversation, conv_id)
    if conv is None:
        return ToolResult(False, f"会话不存在：{conv_id}", {"conversation_id": conv_id})
    old = conv.title
    conv.title = title
    conv.updated_at = datetime.now(UTC)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"会话标题已从「{old}」改为「{title}」。",
        {"conversation_id": conv_id, "old_title": old, "new_title": title},
    )


async def _tool_delete_conversation(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.conversation import Conversation

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除会话不可恢复。请先告知用户该会话标题与消息条数，得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    conv_id = str(args.get("conversation_id") or "").strip()
    if not conv_id:
        return ToolResult(
            False, "缺少 conversation_id。", {"error": "missing_conversation_id"}
        )
    conv = await ctx.session.get(Conversation, conv_id)
    if conv is None:
        return ToolResult(False, f"会话不存在：{conv_id}", {"conversation_id": conv_id})
    title = conv.title
    await ctx.session.delete(conv)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已永久删除会话「{title}」及全部消息。",
        {"conversation_id": conv_id, "title": title},
    )


HANDLERS: dict[str, Any] = {
    "list_tasks": _tool_list_tasks,
    "list_conversations": _tool_list_conversations,
    "get_conversation_messages": _tool_get_conversation_messages,
    "retry_task": _tool_retry_task,
    "cancel_task": _tool_cancel_task,
    "rename_conversation": _tool_rename_conversation,
    "delete_conversation": _tool_delete_conversation,
}
