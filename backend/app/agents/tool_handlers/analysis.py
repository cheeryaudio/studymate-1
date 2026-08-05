# Agent tool implementations grouped by domain.
from __future__ import annotations

import uuid
from typing import Any

from app.agents.tool_runtime import AgentContext, ToolResult
from app.agents.tool_support import _find_paper, _fire_and_forget
from app.models.paper import PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")
from app.agents.tool_handlers.library import _tool_query_rag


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
    _fire_and_forget(_background_analyze(task_id), label="_background_analyze")
    return ToolResult(True, f"已排队分析任务 {task_id}。", {"task_id": task_id})


async def _tool_suggest_angles(ctx: AgentContext, args: dict) -> ToolResult:
    topic = (args.get("topic") or ctx.user_message).strip()
    rag = await _tool_query_rag(
        ctx, {"question": f"基于文献库，与「{topic}」相关的已有研究有哪些？"}
    )
    return ToolResult(
        True,
        f"已检索文献库上下文。\n{rag.summary[:1500]}",
        {"rag": rag.data},
        sse_events=rag.sse_events,
    )


HANDLERS: dict[str, Any] = {
    "analyze_paper": _tool_analyze,
    "suggest_research_angles": _tool_suggest_angles,
}
