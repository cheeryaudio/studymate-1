# 多步 Agent 循环：LLM 选择工具 → 执行 → 观察结果 → 直至生成用户回复。
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.agent_executor import (
    AgentContext,
    ToolResult,
    execute_tool,
    tools_prompt_block,
)
from app.agents.identity_loader import (
    agent_identity_prompt,
    agent_loop_operational_rules,
)
from app.agents.loop_events import AgentLoopEvent
from app.agents.skill_loader import (
    resolve_skill,
    skill_guide_prompt_block,
    skill_playbook_enabled,
)
from app.agents.skill_runner import run_skill_playbook
from app.config import get_settings, llm_is_ready
from app.models.conversation import Message
from app.providers import get_llm_provider
from app.rag.library_helpers import get_library_stats
from app.utils.logger import get_logger

logger = get_logger(__name__)

_AGENT_SYSTEM = """{operational_rules}

{identity_block}

{tools_block}

【文献库统计】{stats_line}

【决策格式】每次只输出一行 JSON（不要 markdown）：
1) 调用工具：{{"type":"tool","name":"<工具名>","arguments":{{...}}}}
2) 回复用户：{{"type":"finish","message":"<完整中文回复>"}}

规则：
- 需要真实数据或系统操作时，必须先 tool，再根据返回的 summary/data 在后续步骤 finish
- 可多步：例如先 list_papers 或 search_local_library，再 ingest_paper，再 query_library_rag
- 用户要求「找 N 篇/条」相关文献：query_library_rag 的 top_k 设为 N，或先 set_rag_top_k 再 RAG；勿编造未检索到的文献
- 外网 search_external_papers 后提醒用户在界面确认；用户说确认下载时用 confirm_pending_downloads
- 删除文献：先 list_papers 或 search_local_library 定位目标并告知用户；用户明确同意后再 delete_paper/delete_papers 且 confirmed=true；未确认时不得删除
- 不要编造 paper_id；从工具返回的 data 中取 id
- 禁止「无法访问 PubMed/Google Scholar」等套话；外网检索用 search_external_papers，本地库用 query_library_rag / search_local_library
- message 应简洁、可执行，说明已完成的系统操作与下一步建议
- 若系统提示中已出现【已匹配预设技能】，必须按技能所列工具顺序执行，勿重新规划流程
"""


@dataclass
class AgentLoopResult:
    assistant_text: str
    events: list[dict[str, Any]] = field(default_factory=list)


def _parse_step_json(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    if "```" in raw:
        m = re.search(r"\{[\s\S]*\}", raw)
        raw = m.group(0) if m else raw
    else:
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            raw = m.group(0)
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


async def _load_history(session: AsyncSession, conversation_id: str, limit: int = 10) -> list[dict[str, str]]:
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    rows = list(reversed(list(result.scalars().all())))
    out: list[dict[str, str]] = []
    for m in rows:
        if m.role in ("user", "assistant") and (m.content or "").strip():
            out.append({"role": m.role, "content": m.content})
    return out


async def run_agent_loop(
    session: AsyncSession,
    *,
    conversation_id: str,
    assistant_message_id: str,
    user_message: str,
    literature_sources: list[str],
    background_tasks: BackgroundTasks,
) -> AsyncGenerator[AgentLoopEvent, None]:
    """
    执行 Agent 循环并产出事件（由 chat SSE 转发）。
    结束时 assistant 消息内容应由调用方根据 finish message 写入。
    """
    settings = get_settings()
    max_steps = max(1, min(int(getattr(settings, "CHAT_AGENT_MAX_STEPS", 8) or 8), 12))

    if not llm_is_ready(settings):
        yield AgentLoopEvent(
            "token",
            "当前 LLM 未配置，无法运行 Agent。请在设置中配置 LLM API Key 或 Ollama。",
        )
        yield AgentLoopEvent("done", "")
        return

    ctx = AgentContext(
        session=session,
        conversation_id=conversation_id,
        assistant_message_id=assistant_message_id,
        user_message=user_message,
        literature_sources=literature_sources,
        background_tasks=background_tasks,
    )

    skill_match = resolve_skill(user_message)
    if skill_match and skill_match.skill.playbook and skill_playbook_enabled():
        async for ev in run_skill_playbook(ctx, skill_match):
            yield ev
        return

    stats = await get_library_stats(session)
    stats_line = (
        f"共 {stats.get('total', 0)} 篇，已向量化 {stats.get('vectorized', 0)} 篇，"
        f"待处理 {stats.get('pending_pipeline', 0)} 篇。"
    )
    identity_block = agent_identity_prompt(mode="agent")
    if skill_match:
        identity_block = identity_block + "\n\n" + skill_guide_prompt_block(skill_match)
        yield AgentLoopEvent(
            "skill_match",
            {
                "skill_id": skill_match.skill.skill_id,
                "name": skill_match.skill.name,
                "description": skill_match.skill.description,
                "mode": "guide",
                "matched_triggers": list(skill_match.matched_triggers),
            },
        )

    system = _AGENT_SYSTEM.format(
        operational_rules=agent_loop_operational_rules(),
        identity_block=identity_block,
        tools_block=tools_prompt_block(),
        stats_line=stats_line,
    )

    history = await _load_history(session, conversation_id)
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    messages.extend(history)
    if not history or history[-1].get("content") != user_message:
        messages.append({"role": "user", "content": user_message})

    llm = get_llm_provider()
    finish_message = ""

    for step in range(max_steps):
        try:
            raw = await llm.chat(messages, temperature=0.15, max_tokens=1024)
        except Exception as e:
            yield AgentLoopEvent("error", str(e))
            return

        parsed = _parse_step_json(raw)
        if not parsed:
            logger.warning("[agent_loop] parse failed step=%s raw=%s", step, raw[:400])
            messages.append(
                {
                    "role": "user",
                    "content": "[系统] 输出格式无效，请只输出一行 JSON：tool 或 finish。",
                }
            )
            continue

        step_type = str(parsed.get("type") or "").strip().lower()

        if step_type == "finish":
            finish_message = str(parsed.get("message") or "").strip()
            if finish_message:
                yield AgentLoopEvent("token", finish_message)
            else:
                yield AgentLoopEvent("token", "（未生成回复内容）")
            yield AgentLoopEvent("done", "")
            return

        if step_type == "tool":
            tool_name = str(parsed.get("name") or "").strip()
            arguments = parsed.get("arguments")
            if not isinstance(arguments, dict):
                arguments = {}

            yield AgentLoopEvent(
                "tool_call",
                {
                    "id": str(uuid.uuid4()),
                    "event_type": "tool_call",
                    "title": tool_name,
                    "status": "running",
                    "payload": {"tool_name": tool_name, "arguments": arguments, "step": step + 1},
                },
            )

            result: ToolResult = await execute_tool(ctx, tool_name, arguments)

            for extra in result.sse_events:
                yield AgentLoopEvent(extra.get("type", "info"), extra.get("content"))

            yield AgentLoopEvent(
                "tool_result",
                {
                    "id": str(uuid.uuid4()),
                    "event_type": "tool_result",
                    "title": tool_name,
                    "status": "success" if result.ok else "failed",
                    "payload": {
                        "tool_name": tool_name,
                        "summary": result.summary,
                        "data": result.data,
                    },
                },
            )

            tool_obs = json.dumps(
                {
                    "ok": result.ok,
                    "summary": result.summary,
                    "data": result.data,
                },
                ensure_ascii=False,
            )[:12000]
            messages.append(
                {
                    "role": "assistant",
                    "content": json.dumps(
                        {"type": "tool", "name": tool_name, "arguments": arguments},
                        ensure_ascii=False,
                    ),
                }
            )
            messages.append(
                {
                    "role": "user",
                    "content": f"[工具 {tool_name} 执行结果]\n{tool_obs}",
                }
            )
            continue

        messages.append(
            {
                "role": "user",
                "content": "[系统] type 须为 tool 或 finish。",
            }
        )

    # 达到步数上限：强制汇总
    try:
        messages.append(
            {
                "role": "user",
                "content": "[系统] 已达最大步数，请根据以上工具结果输出 finish JSON 回复用户。",
            }
        )
        raw = await llm.chat(messages, temperature=0.2, max_tokens=1500)
        parsed = _parse_step_json(raw)
        if parsed and str(parsed.get("type")) == "finish":
            finish_message = str(parsed.get("message") or "")
        else:
            finish_message = raw.strip() or "已完成部分操作，但达到步数上限。请查看上方工具执行结果。"
    except Exception as e:
        finish_message = f"Agent 循环结束（步数上限），且汇总失败：{e}"

    yield AgentLoopEvent("token", finish_message)
    yield AgentLoopEvent("done", "")
