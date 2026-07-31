# 按 SKILL.md 中的 playbook 确定性执行工具链（不经过 LLM 逐步规划）。
from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator

from app.agents.agent_executor import AgentContext, ToolResult, execute_tool
from app.agents.loop_events import AgentLoopEvent
from app.agents.skill_loader import (
    AgentSkill,
    SkillMatch,
    build_skill_variables,
    resolve_playbook_args,
)
from app.config import get_settings, llm_is_ready
from app.providers import get_llm_provider
from app.utils.logger import get_logger

logger = get_logger(__name__)


def _apply_finish_template(
    template: str, variables: dict[str, str], results: list[ToolResult]
) -> str:
    last = results[-1] if results else None
    data = last.data if last else {}
    repl = {
        **variables,
        "summary": (last.summary if last else ""),
        "count": str(
            data.get("count")
            if data.get("count") is not None
            else len(data.get("papers") or [])
        ),
        "query": str(data.get("query", variables.get("$topic", ""))),
        "topic": variables.get("$topic", ""),
    }
    out = template
    for k, v in repl.items():
        out = out.replace("{" + k + "}", str(v))
    return out.strip()


def _finish_from_results(
    skill: AgentSkill, results: list[ToolResult], variables: dict[str, str]
) -> str:
    if skill.finish_from == "template" and skill.finish_template:
        return _apply_finish_template(skill.finish_template, variables, results)

    if skill.finish_from == "compose":
        parts = [r.summary for r in results if r.summary]
        return "\n\n".join(parts) if parts else "技能流程已执行，但未产生摘要。"

    if not results:
        return "技能流程未执行任何工具。"
    last = results[-1]
    if skill.finish_from == "last_tool":
        answer = last.data.get("answer") if isinstance(last.data, dict) else None
        if isinstance(answer, str) and answer.strip():
            return answer.strip()
        return last.summary or "操作已完成。"
    return last.summary or "操作已完成。"


async def run_skill_playbook(
    ctx: AgentContext,
    match: SkillMatch,
) -> AsyncGenerator[AgentLoopEvent, None]:
    skill = match.skill
    if not skill.playbook:
        return

    settings = get_settings()
    max_steps = max(
        1, min(int(getattr(settings, "CHAT_SKILL_MAX_PLAYBOOK_STEPS", 8) or 8), 16)
    )
    variables = build_skill_variables(ctx.user_message)
    results: list[ToolResult] = []

    yield AgentLoopEvent(
        "skill_match",
        {
            "skill_id": skill.skill_id,
            "name": skill.name,
            "description": skill.description,
            "mode": "playbook",
            "matched_triggers": list(match.matched_triggers),
            "steps": [s.tool for s in skill.playbook],
        },
    )

    for step_idx, step in enumerate(skill.playbook[:max_steps]):
        args = resolve_playbook_args(step.args, variables, results)
        yield AgentLoopEvent(
            "tool_call",
            {
                "id": str(uuid.uuid4()),
                "event_type": "tool_call",
                "title": step.tool,
                "status": "running",
                "payload": {
                    "tool_name": step.tool,
                    "arguments": args,
                    "step": step_idx + 1,
                    "skill_id": skill.skill_id,
                    "skill_playbook": True,
                },
            },
        )

        result = await execute_tool(ctx, step.tool, args)
        results.append(result)

        for extra in result.sse_events:
            yield AgentLoopEvent(extra.get("type", "info"), extra.get("content"))

        yield AgentLoopEvent(
            "tool_result",
            {
                "id": str(uuid.uuid4()),
                "event_type": "tool_result",
                "title": step.tool,
                "status": "success" if result.ok else "failed",
                "payload": {
                    "tool_name": step.tool,
                    "summary": result.summary,
                    "data": result.data,
                    "skill_id": skill.skill_id,
                },
            },
        )

        if not result.ok:
            msg = f"技能「{skill.name}」在步骤 {step.tool} 失败：{result.summary}"
            yield AgentLoopEvent("token", msg)
            yield AgentLoopEvent("done", "")
            return

    finish = _finish_from_results(skill, results, variables)

    if skill.finish_from == "llm_once" and llm_is_ready(settings):
        try:
            llm = get_llm_provider()
            obs = json.dumps(
                [
                    {"tool": s.tool, "summary": r.summary}
                    for s, r in zip(skill.playbook, results)
                ],
                ensure_ascii=False,
            )[:8000]
            raw = await llm.chat(
                [
                    {
                        "role": "system",
                        "content": "根据工具执行结果用中文简洁回复用户，不要编造未出现的数据。",
                    },
                    {
                        "role": "user",
                        "content": f"用户问题：{ctx.user_message}\n\n工具结果：\n{obs}",
                    },
                ],
                temperature=0.2,
                max_tokens=3000,
            )
            if raw.strip():
                finish = raw.strip()
        except Exception as e:
            logger.warning("[skill_runner] llm_once failed: %s", e)

    yield AgentLoopEvent("token", finish)
    yield AgentLoopEvent("done", "")
