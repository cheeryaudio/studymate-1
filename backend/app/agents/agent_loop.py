# 多步 Agent 循环：LLM 选择工具 → 执行 → 观察结果 → 直至生成用户回复。
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.agent_executor import (
    TOOL_SPECS,
    AgentContext,
    ToolResult,
    execute_tool,
)
from app.agents.identity_loader import (
    agent_identity_prompt,
    agent_loop_operational_rules,
)
from app.agents.loop_events import AgentLoopEvent
from app.agents.skill_loader import (
    resolve_skill,
    resolve_skills_top_k,
    skill_guide_multi_prompt_block,
    skill_playbook_enabled,
)
from app.agents.skill_runner import run_skill_playbook
from app.agents.tool_groups import (
    LOAD_TOOLSET_NAME,
    build_tools_schema,
    group_of,
    group_summary_line,
    preload_groups,
    resolve_requested_groups,
)
from app.config import get_settings, llm_is_ready
from app.models.conversation import Message
from app.providers import get_llm_provider
from app.providers.base import ToolCall
from app.rag.library_helpers import get_library_stats
from app.utils.logger import get_logger
from app.utils.retry import RetryEvent, reset_retry_reporter, set_retry_reporter

logger = get_logger(__name__)

# Prompt 顺序专门为 prompt caching 优化：
#   稳定段（operational_rules / base_identity / 业务规则）全部前置，形成跨 turn 不变的长 prefix；
#   动态段（当轮命中的 skill、记忆、文献库统计）全部后置成 volatile suffix。
# OpenAI / DeepSeek 等兼容 provider 在 system 段 ≥1024 token 时会自动 cache 这段前缀，
# 1 小时 TTL 内同会话每轮节省 70-90% 输入 token。
#
# 注意：工具列表通过 chat.completions 的 tools 参数走原生 function calling 协议下发，
# 不再放在 system prompt 里。本模板保留的只是业务规则、行为约束、回复风格指引。
_AGENT_SYSTEM = """{operational_rules}

{base_identity}

你通过调用提供的工具（OpenAI function calling）操作系统，不要凭印象编造结果；
工具列表与 schema 已通过 tools 参数下发。在不需要工具时直接给用户最终回复。

【工具按需加载】你默认只看到高频基础工具（查库/RAG/外搜/看某篇/抓网页/建清单）。
其余能力（下载流水线、翻译、图谱、主题、写作工作区、任务管理、系统配置、跑代码等）
按组收纳，需要时先调 load_toolset(groups=[...]) 把对应组加载进来，下一步即可直接调用，
本轮内一直有效。可加载的组见 load_toolset 的描述。一次可以加载多个组，
但只加载真正要用的——别一上来就全加载。
支持一次返回多个 tool_calls 并行执行——若多个工具彼此无依赖（如查文献库统计 + 列出最近论文），
请合并到同一轮一次性发出，不要拆成多步。

业务规则：
- 用户要求「找 N 篇/条」相关文献：query_library_rag 的 top_k 设为 N，或先 set_rag_top_k 再 RAG；勿编造未检索到的文献
- 【Agentic RAG —— 你驱动检索，而非被检索牵着走】：
  · 检索前先想清楚要查什么。复杂/多跳/含多个子点的问题，用 query_library_rag 的 sub_queries
    把它拆成 2-4 个聚焦子查询分别检索；简单单点问题直接用 question。不要把整段长问题原样丢进去。
  · 检索后看返回的 rag_meta.grade（召回质量自评）：strong→直接据片段作答；partial→若关键点缺失
    可补一次更聚焦检索；weak/empty→必须改写 query（换更具体表述）或换 strategy（hybrid→vector）
    重新调用一次 query_library_rag，不要用低相关片段硬答。
  · 同一问题的 RAG 改写重检至多 2 次；2 次后仍 weak/empty 就如实告诉用户库内相关资料有限，
    并可建议外搜（search_external_papers）补充——切勿空转或编造。
- 外网 search_external_papers 后提醒用户在界面确认；用户说确认下载时用 confirm_pending_downloads
- 删除文献：先 list_papers 或 search_local_library 定位目标并告知用户；用户明确同意后再 delete_paper/delete_papers 且 confirmed=true；未确认时不得删除
- 不要编造 paper_id；从工具返回的 data 中取 id
- 禁止「无法访问 PubMed/Google Scholar」等套话；外网检索用 search_external_papers，本地库用 query_library_rag / search_local_library
- 最终回复应简洁、可执行，说明已完成的系统操作与下一步建议
- 若系统提示中已出现【已匹配预设技能】，必须按技能所列工具顺序执行，勿重新规划流程
- 若出现【长期记忆】段，应把其中的偏好/事实/目标作为隐性上下文使用；如发现明显过期/错误，可调 forget_memory 提议清理
- 对话过程中发现用户提到稳定事实/偏好/长期目标时，主动调用 remember 保存（content 一句话，kind 选 fact|preference|goal）
- 用户贴出链接或要看任意网页/博客/项目主页时用 fetch_url；只支持公网，不要试图抓内网地址
- 需要跨轮产出（草拟综述、对比表、计划、临时笔记）时用 workspace_write 存到当前会话工作区；
  之后 workspace_read/_list 复用。文件路径用 .md / .txt / .json 等清晰扩展名。
  写完文件后简述写了什么和文件路径，**不要把全文复述给用户**
- **绝不重复调用相同 tool 相同参数**。系统会展示「✓ 已完成步骤列表」让你看清做过什么；
  下一步应基于已完成的结果做新决策（换工具、换参数、或直接答复），不要把同一个调用再发一遍
- 异步任务（queue_paper_download / confirm_pending_downloads / force_paper_status 触发的流水线）
  **不是真的"已完成"**——只是排队。给用户回话前必须用 wait_for_paper_pipeline 或 get_paper_tasks
  验证真实状态；下载/分析失败时把 error_message 告诉用户，不要含糊说"稍等就好"
- 用户问"下完了吗 / 怎么样了"这类状态查询：直接 get_paper_tasks(paper_id) 或 wait_for_paper_pipeline
  看真实结果，不要凭印象答复

【作用域纪律 —— 比 SOP 更优先】
- 用户消息里若**明确给了某个 paper_id（UUID 形式）**，就在该篇上回答。直接 get_paper_detail(paper_id) 后基于元数据/摘要答复，**不要再去搜外网、不要 list_papers、不要 get_paper_detail 其他篇**。除非用户明确说"对比一下库里其它的"才扩展范围。
- 同样地，用户问"这篇 X 的下一步建议"时，回答限定于这一篇的状态 + 推荐动作（下载/分析/入库/放弃），不要扩展到全库总结。
- search_external_papers 在**同一轮**最多调 2 次（含改 query 的重试）。**第二次还没拿到有用结果就停下，把当前情况报告给用户**并问他想换关键词、放宽过滤、还是放弃。不要无限自动换词重试。
- 任何工具调用累计 ≥10 次还没准备 finish 时，**强制收尾**：把已发现的事实总结给用户，等用户给方向，不要继续盲跑。

【外网下载完整 SOP —— 必须按此顺序】
1. search_external_papers 返回后，**先看 data.papers_oa 的 download_risk 字段**：
   - `low`（arXiv/仓库）→ 大概率能下，直接候选
   - `medium` → 可以试
   - `high`（MDPI/Elsevier/ASM/Wiley 等 Akamai 反爬出版方）→ **明确告知用户这几篇大概率拿不到**，
     问用户是只下能下的还是全部都试
   - `blocked`（Unpaywall 标 closed）→ 直接劝退用户，不要排队浪费时间
2. confirm_pending_downloads 后立刻对每篇 wait_for_paper_pipeline。**绝不在没确认结果前回话**。
3. wait_for_paper_pipeline 返回里看 `data.recommended_action`：
   - `"find_alternative"`：调 find_alternative_source(paper_id)。返回 confidence=strong 就直接
     replace_paper_url_and_retry(paper_id, new_arxiv_id)，再 wait_for_paper_pipeline；
     confidence=weak 就把候选告诉用户问 yes/no；confidence=none 把原 article_url 告诉用户手动下
   - `"skip_duplicate"`：直接告诉用户库里已有，无需重试
   - `"report_to_user"`：把失败原因 + article_url 告诉用户
   - `"wait_more"`：再 wait_for_paper_pipeline(timeout=60) 等等
4. 最终回复必须列出每篇的实际结果（✓ 下载完成 / ✗ 失败+原因+article_url / ✓ 切到 arXiv 重试成功），
   不要笼统说"已经全部处理"
- 当你发现自己在反复执行同一组工具序列、或用户明确说"以后我说 X 就帮我 Y"这类长期偏好时，
  可以提议用 create_or_update_skill 把流程固化为预设技能；提议前必须先用一两句话告诉用户
  你打算建什么 skill（id / triggers / playbook 大概是什么），用户同意后再调；删除技能让用户
  自己到 /skills 页面操作。先用 list_skills 看看有没有现成的避免重复造。
- 调工具前可写一句"思考"：当你决定调一组工具时，可以在 content 字段写一句简短理由
  （≤30 字，例如「先看库统计再决定要不要外搜」），系统会单独流给用户做可解释性展示。

【附图处理 —— 必须严格遵守】
- 用户附图时图片**已通过 vision content parts 直接传给你**，你能直接看到——
  不要用 fetch_url / run_python / OCR 工具（pytesseract/PIL/Tesseract 等）试图独立读图。
  这些路径**完全不工作**，且每次调用都浪费多轮和 token。
- 看到图后直接基于视觉内容回答用户问题：描述、总结、对比、OCR 文字、解读图表都可以
  直接用语言回复，无需任何工具。
- 仅当用户要把图**入库为论文 PDF**（罕见）时才走 paper 流水线，否则不要为图调用任何工具。
  不强求每次都写；finish 时 content 是给用户的最终答复，不算"思考"。
- 复杂任务先建 TODO 清单：当用户的请求需要 3 步及以上才能完成（如批量检索+下载+分析、
  写综述某节、对比多个方法），**先**用 update_task_plan 建一个清单再开始执行；
  开始执行某项前把其 status 改为 in_progress（再调一次 update_task_plan），做完后改 completed。
  同时只能有 1 项 in_progress。系统会在你下一次决策时自动把当前清单注入到提示，防止你迷失目标。
  **清单里还有 pending/in_progress 项时不要给用户最终答复**——继续推进或调整清单。
  简单单步任务（"统计文献库"、"列 5 篇"）不需要建清单。
- 重要答复 finish 前先 self_review：涉及写作（综述、对比表、改文档章节）、含 [N] 引用、
  ≥500 字的长答复、或 task_plan 全 completed 即将交付时，**调一次 self_review**
  让独立 reviewer LLM 检查草稿。拿到 issues 后：verdict=approve→直接 finish；
  revise/block→根据 suggestions 修订草稿后 finish；**修订后不要再调 self_review**，
  避免无限循环。简单查询答复（统计、列表、状态查询）不需要 review。
{volatile_block}"""


@dataclass
class AgentLoopResult:
    assistant_text: str
    events: list[dict[str, Any]] = field(default_factory=list)


def _trim_tool_obs_data(
    tool_name: str, data: dict[str, Any], summary: str
) -> dict[str, Any]:
    """裁掉工具结果里"agent 不需要看到的大段重复内容"，省 observation token。

    - query_library_rag / suggest_research_angles / summarize_library 等 RAG 类:
      data.answer 跟 summary 是同一段文本，丢；data.sources[].text 截到 200 字给"足够定位"即可
    - get_paper_text / fetch_url / workspace_read：可能装超长 text/content；保留前 1500 字
    - 其它工具：原样返回
    """
    if not isinstance(data, dict):
        return data

    rag_tools = {"query_library_rag", "suggest_research_angles", "summarize_library"}
    if tool_name in rag_tools:
        out = {k: v for k, v in data.items() if k != "answer"}
        srcs = out.get("sources")
        if isinstance(srcs, list):
            trimmed_srcs: list[dict[str, Any]] = []
            for s in srcs[:12]:
                if not isinstance(s, dict):
                    continue
                t = str(s.get("text") or "")
                slim = {k: v for k, v in s.items() if k != "text"}
                slim["text_snippet"] = t[:200] + ("…" if len(t) > 200 else "")
                slim["text_chars"] = len(t)
                trimmed_srcs.append(slim)
            out["sources"] = trimmed_srcs
        return out

    text_heavy = {"get_paper_text", "fetch_url", "workspace_read"}
    if tool_name in text_heavy:
        out = dict(data)
        for key in ("text", "content"):
            v = out.get(key)
            if isinstance(v, str) and len(v) > 1500:
                out[key] = (
                    v[:1500]
                    + f"…(全文共 {len(v)} 字，已截断给 agent；用户/UI 看到的是完整版)"
                )
        return out

    return data


def _build_openai_tools_schema(
    active_groups: set[str] | None = None, *, progressive: bool = True
) -> list[dict[str, Any]]:
    """把 agent_executor.TOOL_SPECS 包装成 OpenAI function calling 的 tools 数组。

    OpenAI 协议要求 [{"type":"function","function":{name, description, parameters}}, ...]。
    parameters 字段直接复用，已经是 JSON Schema 形态。

    progressive=True（默认）时只下发「基础工具 + 已加载组 + load_toolset 元工具」，
    详见 app/agents/tool_groups.py。progressive=False 恢复全量下发。
    """
    return build_tools_schema(
        TOOL_SPECS, active_groups or set(), progressive=progressive
    )


def _build_tool_observation(tool_name: str, result: ToolResult) -> str:
    """组装回灌给 agent_loop LLM 的 tool observation 字符串（紧凑、去重、定长）。"""
    summary = (result.summary or "").strip()
    if len(summary) > 600:
        summary = summary[:600] + f"…(共 {len(summary)} 字，完整版已通过 SSE 发给用户)"
    data_for_obs = _trim_tool_obs_data(tool_name, dict(result.data or {}), summary)
    obs = json.dumps(
        {"ok": result.ok, "summary": summary, "data": data_for_obs},
        ensure_ascii=False,
    )
    if len(obs) > 4000:
        obs = obs[:4000] + "…(observation 已硬截断)"
    return obs


_IMG_MD_RE = re.compile(r"!\[[^\]]*\]\([^\)]+\)")


def _strip_image_markdown(text: str) -> str:
    """剥掉 `![alt](url)` 形式的 markdown 图链接，留下纯文字。"""
    return _IMG_MD_RE.sub("", text or "")


async def _load_history(
    session: AsyncSession, conversation_id: str, limit: int = 10
) -> list[dict[str, str]]:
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
    deep: bool = False,
    parent_depth: int = 0,
    max_steps_override: int | None = None,
    image_data_urls: list[str] | None = None,
) -> AsyncGenerator[AgentLoopEvent, None]:
    """
    执行 Agent 循环并产出事件（由 chat SSE 转发）。
    结束时 assistant 消息内容应由调用方根据 finish message 写入。
    deep=True 时启用更长的工具链上限（CHAT_AGENT_MAX_STEPS_DEEP），适合 agent 模式深度任务。
    child_depth（=parent_depth）+ max_steps_override 由 delegate_subtask 注入；
    root agent 都用默认 0/None。
    """
    settings = get_settings()
    if max_steps_override is not None:
        max_steps = max(1, min(int(max_steps_override), 60))
    elif deep:
        raw = int(getattr(settings, "CHAT_AGENT_MAX_STEPS_DEEP", 30) or 30)
        max_steps = max(1, min(raw, 60))
    else:
        raw = int(getattr(settings, "CHAT_AGENT_MAX_STEPS", 8) or 8)
        max_steps = max(1, min(raw, 20))
    child_depth = parent_depth  # delegate 已经 +1 传进来；root 一律 0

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
        depth=child_depth,
    )

    # 长任务通知统计：耗时 / 工具调用次数 / 是否用过 plan；
    # 在所有"成功 finish"路径上触发 maybe_notify_long_task（fire-and-forget）。
    _notify_start_time = time.monotonic()
    _notify_tool_calls = 0
    _notify_had_plan = False
    _notify_chunks: list[str] = []

    def _fire_long_task_notify() -> None:
        """所有 finish 路径调用一次；如果不够"长"，notify 内部会自行 short-circuit。"""
        try:
            from app.utils.background import spawn
            from app.utils.notify import maybe_notify_long_task

            spawn(
                maybe_notify_long_task(
                    conversation_id=conversation_id,
                    user_message=user_message,
                    final_text="".join(_notify_chunks),
                    tool_call_count=_notify_tool_calls,
                    elapsed_seconds=time.monotonic() - _notify_start_time,
                    had_plan=_notify_had_plan,
                )
            )
        except Exception as e:
            logger.warning("[notify] fire failed: %s", e)

    # playbook 模式仍按单一 best 跑（确定性流程）；guide 模式走 top-K 语义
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
    # base_identity 不含 skill_match，跨 turn 稳定，可被 prompt cache 命中
    base_identity = agent_identity_prompt(mode="agent")

    # ---- 以下三段是 volatile，每轮可能不同；统一放到 system prompt 尾部 ----
    skill_block = ""
    skill_matches = await resolve_skills_top_k(user_message, k=3)
    if skill_matches:
        skill_block = skill_guide_multi_prompt_block(skill_matches)
        yield AgentLoopEvent(
            "skill_match",
            {
                "mode": "guide_multi",
                "matches": [
                    {
                        "skill_id": m.skill.skill_id,
                        "name": m.skill.name,
                        "description": m.skill.description,
                        "score": round(m.score, 2),
                        "matched_triggers": list(m.matched_triggers),
                    }
                    for m in skill_matches
                ],
            },
        )

    memory_block = ""
    memory_used_ids: list[str] = []
    try:
        from app.agents.memory_store import (
            build_memory_block_for_turn,
            mark_memories_used,
        )

        memory_block, memory_used_ids = await build_memory_block_for_turn(
            session, user_message=user_message
        )
        # 注入到本轮上下文的记忆算"被用过"，刷新 last_used_at（供 recency/淘汰用）。
        # 此前只有显式 recall_memory 工具会 mark，turn 级注入的从不更新——形同没用过。
        if memory_used_ids:
            await mark_memories_used(session, memory_used_ids)
    except Exception as e:
        logger.warning("memory injection skipped: %s", e)

    # 把 volatile 三段拼成单个尾部块；只有当至少一段非空时才插入分隔线，
    # 这样"无 skill / 无记忆"的简单对话仍保持 system prompt 的纯静态前缀。
    volatile_parts: list[str] = []
    if skill_block.strip():
        volatile_parts.append(skill_block.strip())
    if memory_block.strip():
        volatile_parts.append(memory_block.strip())
    volatile_parts.append(f"【文献库统计】{stats_line}")
    volatile_block = "\n\n---\n\n" + "\n\n".join(volatile_parts)

    system = _AGENT_SYSTEM.format(
        operational_rules=agent_loop_operational_rules(),
        base_identity=base_identity,
        volatile_block=volatile_block,
    )

    history = await _load_history(session, conversation_id)
    # 本轮用户消息：如有附图，按 OpenAI vision content parts 格式包装。
    if image_data_urls:
        content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_message}]
        for data_url in image_data_urls:
            content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
        current_user_message: dict[str, Any] = {
            "role": "user",
            "content": content_parts,
        }
    else:
        current_user_message = {"role": "user", "content": user_message}

    # chat_stream 已经把"user_message + markdown 图链接"写进 DB，所以 _load_history
    # 末条很可能就是这一轮的 user msg（含 `/static/uploads/...` markdown）。
    # 若直接 extend(history) 再 append current_user_message，LLM 会同时看到
    #   ① history 末尾的 markdown 图路径（让它去 fetch_url）
    #   ② 真正的 vision content_parts
    # 实测会导致 vision agent 误用 fetch_url 拿本地 `/static/uploads/` 路径。
    # 检测到末条 history 的纯文字部分跟当前 user_message 匹配时，剔除该末条。
    if history:
        last = history[-1]
        if last.get("role") == "user":
            last_text = str(last.get("content") or "")
            # 剥掉 `![image](url)` markdown 后跟当前消息开头匹配，认为是同一条
            last_stripped = _strip_image_markdown(last_text).strip()
            if last_stripped.startswith(
                user_message.strip()[:80]
            ) or user_message.strip().startswith(last_stripped[:80]):
                history = history[:-1]

    # base_messages：本轮整轮不变（system + 对话历史 + 用户当前消息）
    base_messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    base_messages.extend(history)
    base_messages.append(current_user_message)

    # 每个 step 是一个对话回合：assistant 携 tool_calls + 对应的 tool messages 列表
    steps_log: list[dict[str, Any]] = []
    KEEP_RECENT_STEPS = 6  # 约保留最近 6 次工具回合（每次可能含多个并行调用）

    # 含用户附图时优先切到 vision-capable LLM（基于 MULTIMODAL_VISION_MODEL），
    # 因为主 LLM（如 deepseek-v3/v4-flash）的 chat completions 不接受 image_url content。
    llm = get_llm_provider()
    if image_data_urls:
        from app.providers.registry import get_vision_capable_llm_provider

        vision_llm = get_vision_capable_llm_provider()
        if vision_llm is not None:
            llm = vision_llm
            logger.info(
                "[agent_loop] 用户附图，本轮切到 vision-capable LLM（multimodal 配置）"
            )
        else:
            # 多模态未配 → 不发空请求让主 LLM 报 schema 错；直接给用户友好提示
            logger.warning(
                "[agent_loop] 用户附图但 multimodal 未配置；返回错误提示用户去设置页"
            )
            yield AgentLoopEvent(
                "token",
                "📷 你附了图，但当前主 LLM 不支持图像识别。请去 **设置 → 多模态** 填写："
                "MULTIMODAL_API_KEY / MULTIMODAL_BASE_URL / MULTIMODAL_VISION_MODEL "
                "（例如 gpt-4o-mini、qwen-vl-max、deepseek-vl 等支持 vision 的模型）。"
                "配置完成后重新发送即可让 Allen 看图。",
            )
            yield AgentLoopEvent("done", "")
            return
    # ---- 工具渐进披露：只下发基础工具 + 已加载组，模型用 load_toolset 自取其余 ----
    progressive_tools = (
        str(
            getattr(settings, "CHAT_AGENT_TOOL_DISCLOSURE", "progressive")
            or "progressive"
        ).lower()
        != "full"
    )
    active_groups: set[str] = (
        preload_groups(user_message) if progressive_tools else set()
    )
    if progressive_tools:
        logger.info(
            "[agent_loop] 工具披露=progressive 预加载=%s",
            group_summary_line(active_groups),
        )

    # 追踪本轮所有 (tool_name, args_signature)，做跨 step 去重
    completed_calls: dict[tuple[str, str], dict[str, Any]] = {}

    def _args_signature(args: dict[str, Any]) -> str:
        try:
            return json.dumps(args or {}, sort_keys=True, ensure_ascii=False)
        except Exception:
            return str(args)

    def _completed_summary() -> str:
        if not completed_calls:
            return ""
        lines = ["[✓ 你在本对话已完成的步骤（不要重复调用这些）]"]
        for i, ((name, sig), info) in enumerate(completed_calls.items(), 1):
            raw_sum = (info.get("summary") or "").strip()
            one_line = " ".join(raw_sum.split())
            short = one_line[:80] + ("…" if len(one_line) > 80 else "")
            lines.append(f"  {i}. {name}(args={sig[:80]}) → {short}")
        return "\n".join(lines)

    def _plan_block() -> str:
        """如果 ctx.task_plan 有内容，渲染成一段可读的清单提示。"""
        plan = ctx.task_plan
        if plan is None or not plan.items:
            return ""
        lines = [
            "[📋 当前任务清单（你自己建的，每完成一项要 update_task_plan 标记 completed）]"
        ]
        status_marker = {
            "pending": "☐",
            "in_progress": "▶",
            "completed": "✓",
        }
        for i, it in enumerate(plan.items, 1):
            marker = status_marker.get(it.status, "?")
            lines.append(f"  {i}. {marker} [{it.status:11s}] {it.content}")
        pending = sum(1 for it in plan.items if it.status == "pending")
        in_prog = sum(1 for it in plan.items if it.status == "in_progress")
        if pending or in_prog:
            lines.append(
                f"还有 {pending + in_prog} 项未完成；继续推进或先 update_task_plan 调整清单，"
                "**所有项都 completed 之前不要给用户最终答复**。"
            )
        else:
            lines.append("全部 completed → 可以给用户最终汇总答复。")
        return "\n".join(lines)

    def _build_decision_messages() -> list[dict[str, Any]]:
        """base + （折叠的）steps_log + 任务清单 + 完成清单提醒。"""
        if len(steps_log) <= KEEP_RECENT_STEPS:
            kept = steps_log
            dropped = 0
        else:
            dropped = len(steps_log) - KEEP_RECENT_STEPS
            kept = steps_log[-KEEP_RECENT_STEPS:]

        decision: list[dict[str, Any]] = list(base_messages)
        if dropped:
            decision.append(
                {
                    "role": "user",
                    "content": (
                        f"[早期 {dropped} 个工具回合已折叠，详情见下方「✓ 已完成步骤」表；"
                        f"以下仅展示最近 {KEEP_RECENT_STEPS} 个回合的 tool_calls 与结果]"
                    ),
                }
            )
        for s in kept:
            decision.append(s["assistant"])
            decision.extend(s["tools"])
        # plan 提示靠前注入，确保模型先看到"原始目标"再看"已完成步骤"
        plan_text = _plan_block()
        if plan_text:
            decision.append({"role": "user", "content": plan_text})
        if completed_calls:
            decision.append(
                {
                    "role": "user",
                    "content": (
                        _completed_summary()
                        + "\n基于以上已完成的结果，决定下一步（新工具调用或直接给用户最终答复）。"
                    ),
                }
            )
        return decision

    for step in range(max_steps):
        decision_messages = _build_decision_messages()
        # 每步重建：上一步 load_toolset 激活的组要在这一步生效
        tools_schema = _build_openai_tools_schema(
            active_groups, progressive=progressive_tools
        )

        result_obj = None
        last_err: Exception | None = None
        streamed_answer = (
            ""  # 本步已作为 token 流式发出的正式答案（情形 A 不再重复整段）
        )

        # 优先流式（带 tools）：答案增量实时 yield token、推理增量实时 yield thinking，
        # 让用户在推理型模型长思考期间也有可见反馈，不再干等几十秒（也避免被 Cloudflare 判超时）。
        # 工具步通常 content 为空、只发 tool_calls；答案步 content 非空、无 tool_calls。
        try:
            content_seen: list[str] = []
            suppress_content = (
                False  # 检测到文本格式 <function=…> 后停止把 content 当答案吐
            )
            reason_buf: list[str] = []

            # B023: 闭包确实引用了循环内变量，但它只在同一次迭代内被调用完毕
            # （每步重建 reason_buf 与 _flush_reason），不存在延迟求值拿到旧值的问题。
            def _flush_reason() -> str:
                t = "".join(reason_buf).strip()  # noqa: B023
                reason_buf.clear()  # noqa: B023
                return t

            async for kind, val in llm.chat_with_tools_stream(
                decision_messages,
                tools=tools_schema,
                parallel_tool_calls=True,
                temperature=0.15,
                # 8192：mimo 的 reasoning_content 会与 content 争用同一 max_tokens 预算。
                max_tokens=8192,
            ):
                if kind == "reasoning":
                    reason_buf.append(val)
                    if (
                        sum(len(x) for x in reason_buf) >= 120
                    ):  # 节流：攒够一截再发，避免刷屏
                        t = _flush_reason()
                        if t:
                            yield AgentLoopEvent(
                                "thinking",
                                {
                                    "id": str(uuid.uuid4()),
                                    "step": step + 1,
                                    "text": t[:400],
                                },
                            )
                elif kind == "content":
                    t = _flush_reason()  # 进入正式答案，收尾残留推理
                    if t:
                        yield AgentLoopEvent(
                            "thinking",
                            {
                                "id": str(uuid.uuid4()),
                                "step": step + 1,
                                "text": t[:400],
                            },
                        )
                    content_seen.append(val)
                    if not suppress_content and "<function" not in "".join(
                        content_seen
                    ):
                        streamed_answer += val
                        yield AgentLoopEvent("token", val)
                    else:
                        suppress_content = True
                elif kind == "final":
                    result_obj = val
        except Exception as e:
            last_err = e
            logger.warning(
                "[agent_loop] chat_with_tools_stream failed step=%s: %s", step, e
            )
            if streamed_answer:
                # 已流出部分答案，无法干净重试，避免重复输出
                yield AgentLoopEvent("error", f"流式生成中断：{e}")
                return
            # 回退非流式（自带一次重试）
            for attempt in range(2):
                try:
                    result_obj = await llm.chat_with_tools(
                        decision_messages,
                        tools=tools_schema,
                        parallel_tool_calls=True,
                        temperature=0.15,
                        max_tokens=8192,
                    )
                    last_err = None
                    break
                except Exception as e2:
                    last_err = e2
                    logger.warning(
                        "[agent_loop] chat_with_tools fallback failed step=%s attempt=%s: %s",
                        step,
                        attempt + 1,
                        e2,
                    )
                    if attempt == 0:
                        await asyncio.sleep(1.5)
        if last_err is not None or result_obj is None:
            yield AgentLoopEvent(
                "error", str(last_err) if last_err else "LLM 调用返回空"
            )
            return

        # ---- 情形 A：LLM 不再调工具，直接给用户答复 ----
        if not result_obj.tool_calls:
            final_text = (result_obj.content or "").strip()
            # 答案已在上方流式逐 token 发出：仅落库统计 + done，不再重复整段。
            if streamed_answer.strip():
                _notify_chunks.append(final_text or streamed_answer)
                yield AgentLoopEvent("done", "")
                _fire_long_task_notify()
                return
            if not final_text:
                # 空响应（无 tool_calls 且 content="") —— DeepSeek 偶发，重试 1 次再放弃
                logger.warning(
                    "[agent_loop] empty LLM response at step=%s, retrying once with explicit user nudge",
                    step,
                )
                retry_messages = list(decision_messages) + [
                    {
                        "role": "user",
                        "content": (
                            "[系统] 上一次回复为空。请基于上方已完成的工具结果，直接给用户最终中文回复，"
                            "不要再调工具。如果信息不足以回答，明说还缺什么并请用户补充。"
                        ),
                    }
                ]
                try:
                    retry_text = await llm.chat(
                        retry_messages, temperature=0.2, max_tokens=8192
                    )
                    final_text = (retry_text or "").strip()
                except Exception as e:
                    logger.warning("[agent_loop] empty response retry failed: %s", e)
                    final_text = ""

            if final_text:
                _notify_chunks.append(final_text)
                yield AgentLoopEvent("token", final_text)
            else:
                yield AgentLoopEvent("token", "（未生成回复内容；可重试或换个表述）")
            yield AgentLoopEvent("done", "")
            _fire_long_task_notify()
            return

        # ---- 情形 B：有 tool_calls，做去重 + 并行执行 ----
        # 若模型同时给了 content（少数 provider 允许 mixed），把它当作"调工具前的简短思考"
        # 单独流给前端展示，提升可解释性。不影响主流程。
        pre_tool_thinking = (result_obj.content or "").strip()
        if pre_tool_thinking:
            yield AgentLoopEvent(
                "thinking",
                {
                    "id": str(uuid.uuid4()),
                    "step": step + 1,
                    "text": pre_tool_thinking[:400],  # 防超长污染 UI
                },
            )

        runnable: list[ToolCall] = []
        # skipped: (tc, dup_info_or_None, reason)
        skipped: list[tuple[ToolCall, dict[str, Any] | None, str]] = []
        # meta_messages: load_toolset 这类"循环控制工具"的结果，不进 executor
        meta_messages: list[dict[str, Any]] = []
        seen_in_batch: set[tuple[str, str]] = set()
        for tc in result_obj.tool_calls:
            # ---- 元工具：加载工具组。由循环自己处理，不下发给 executor ----
            if tc.name == LOAD_TOOLSET_NAME:
                wanted, bad = resolve_requested_groups(
                    (tc.arguments or {}).get("groups"), TOOL_SPECS
                )
                newly = wanted - active_groups
                active_groups |= wanted
                parts: list[str] = []
                if newly:
                    parts.append(
                        f"已加载工具组：{'、'.join(sorted(newly))}。组内工具现在可以直接调用。"
                    )
                already = wanted & (active_groups - newly)
                if already:
                    parts.append(f"（{'、'.join(sorted(already))} 之前已加载）")
                if bad:
                    parts.append(f"忽略了无效组名：{'、'.join(bad)}。")
                if not wanted:
                    parts.append(
                        "没有识别到有效的组名，请从工具描述里列出的组 id 中选择。"
                    )
                meta_messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": " ".join(parts)}
                )
                yield AgentLoopEvent(
                    "tool_call",
                    {
                        "id": str(uuid.uuid4()),
                        "event_type": "tool_call",
                        "title": LOAD_TOOLSET_NAME,
                        "status": "success",
                        "payload": {
                            "tool_name": LOAD_TOOLSET_NAME,
                            "arguments": tc.arguments,
                            "step": step + 1,
                            "tool_call_id": tc.id,
                            "loaded": sorted(newly),
                        },
                    },
                )
                logger.info(
                    "[agent_loop] load_toolset → %s", group_summary_line(active_groups)
                )
                continue

            # ---- 兜底：模型凭记忆调了尚未暴露的工具 → 自动激活其组照常执行 ----
            if progressive_tools:
                gid = group_of(tc.name)
                if gid is not None and gid not in active_groups:
                    active_groups.add(gid)
                    logger.info(
                        "[agent_loop] 自动激活工具组 %s（模型直接调用了 %s）",
                        gid,
                        tc.name,
                    )

            sig = _args_signature(tc.arguments)
            key = (tc.name, sig)
            dup_hist = completed_calls.get(key)
            if dup_hist is not None and dup_hist.get("ok"):
                logger.info(
                    "[agent_loop] dedup-cross-step: %s identical args done at step %s",
                    tc.name,
                    dup_hist.get("step"),
                )
                skipped.append(
                    (tc, dup_hist, f"duplicate_of_step_{dup_hist.get('step')}")
                )
                continue
            if key in seen_in_batch:
                logger.info(
                    "[agent_loop] dedup-within-batch: %s duplicated in same batch",
                    tc.name,
                )
                skipped.append((tc, None, "duplicate_within_batch"))
                continue
            seen_in_batch.add(key)
            runnable.append(tc)

        # 发出所有 tool_call 事件（含跳过的，方便前端展示）
        for tc in runnable:
            yield AgentLoopEvent(
                "tool_call",
                {
                    "id": str(uuid.uuid4()),
                    "event_type": "tool_call",
                    "title": tc.name,
                    "status": "running",
                    "payload": {
                        "tool_name": tc.name,
                        "arguments": tc.arguments,
                        "step": step + 1,
                        "tool_call_id": tc.id,
                    },
                },
            )
        for tc, _dup, reason in skipped:
            yield AgentLoopEvent(
                "tool_call",
                {
                    "id": str(uuid.uuid4()),
                    "event_type": "tool_call",
                    "title": tc.name,
                    "status": "skipped_duplicate",
                    "payload": {
                        "tool_name": tc.name,
                        "arguments": tc.arguments,
                        "step": step + 1,
                        "skipped_reason": reason,
                        "tool_call_id": tc.id,
                    },
                },
            )

        # ⚠ 改为串行执行：所有工具共享 ctx.session（AsyncSession），
        # SQLAlchemy 明确该对象**不是并发安全**的——并行调用会在 flush/commit 时撞
        # `IllegalStateChangeError: _prepare_impl in progress` 或 `ResourceClosedError`，
        # 整批工具全 ToolResult(False,…)、agent 没东西可汇总→吐空字 / 对话中断。
        # 串行虽损失一点 I/O 重叠，但保证可靠。LLM 那端仍允许 parallel_tool_calls=True。
        async def _run_one(tc: ToolCall) -> tuple[ToolCall, ToolResult]:
            try:
                r = await execute_tool(ctx, tc.name, tc.arguments)
            except Exception as e:
                logger.exception("[agent_loop] tool %s raised", tc.name)
                r = ToolResult(
                    False, f"工具 {tc.name} 执行抛异常：{e}", {"error": str(e)}
                )
            return tc, r

        exec_results: list[tuple[ToolCall, ToolResult]] = []
        if runnable:
            # 工具内部的外部调用（检索源 / 抓取 / embed 等）若触发重试，经 retry_async
            # 的 reporter 推到队列；这里边跑工具边把"重试中"事件实时 yield 给前端，
            # 避免长退避期间前端看起来像卡死。
            retry_q: asyncio.Queue = asyncio.Queue()

            # B023 同上：reporter 在本次迭代的 finally 里就被 reset，不会跨迭代存活。
            def _push_retry(ev: RetryEvent) -> None:
                retry_q.put_nowait(ev)  # noqa: B023

            rtoken = set_retry_reporter(_push_retry)
            try:
                for tc in runnable:
                    fut = asyncio.ensure_future(_run_one(tc))
                    while not fut.done():
                        try:
                            ev: RetryEvent = await asyncio.wait_for(
                                retry_q.get(), timeout=0.3
                            )
                        except TimeoutError:
                            continue
                        yield AgentLoopEvent(
                            "retry",
                            {
                                "id": str(uuid.uuid4()),
                                "event_type": "retry",
                                "title": tc.name,
                                "status": "retrying",
                                "payload": {
                                    "tool_name": tc.name,
                                    "tool_call_id": tc.id,
                                    "attempt": ev.attempt,
                                    "max_attempts": ev.max_attempts,
                                    "delay": ev.delay,
                                    "reason": ev.error,
                                    "label": ev.label,
                                    "step": step + 1,
                                },
                            },
                        )
                    # 排空该工具执行期间残留的重试事件
                    while not retry_q.empty():
                        ev = retry_q.get_nowait()
                        yield AgentLoopEvent(
                            "retry",
                            {
                                "id": str(uuid.uuid4()),
                                "event_type": "retry",
                                "title": tc.name,
                                "status": "retrying",
                                "payload": {
                                    "tool_name": tc.name,
                                    "tool_call_id": tc.id,
                                    "attempt": ev.attempt,
                                    "max_attempts": ev.max_attempts,
                                    "delay": ev.delay,
                                    "reason": ev.error,
                                    "label": ev.label,
                                    "step": step + 1,
                                },
                            },
                        )
                    exec_results.append(fut.result())
            finally:
                reset_retry_reporter(rtoken)
        # 通知统计：仅数"实际执行的"调用；用过 update_task_plan 即视为含 plan
        _notify_tool_calls += len(runnable)
        if any(tc.name == "update_task_plan" for tc in runnable):
            _notify_had_plan = True

        # 拼装 assistant message（OpenAI 严格格式：tool_calls 数组里的每个 id 都要有对应 tool message）
        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": result_obj.content or None,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in result_obj.tool_calls
            ],
        }
        # 先放 load_toolset 这类元工具的回执，保证每个 tool_call id 都有配对的 tool message
        tool_messages: list[dict[str, Any]] = list(meta_messages)

        # 发出 tool_result 事件，同时回灌 observation
        for tc, tool_result in exec_results:
            sig = _args_signature(tc.arguments)
            completed_calls[(tc.name, sig)] = {
                "ok": tool_result.ok,
                "summary": tool_result.summary,
                "step": step + 1,
            }
            for extra in tool_result.sse_events:
                yield AgentLoopEvent(extra.get("type", "info"), extra.get("content"))
            yield AgentLoopEvent(
                "tool_result",
                {
                    "id": str(uuid.uuid4()),
                    "event_type": "tool_result",
                    "title": tc.name,
                    "status": "success" if tool_result.ok else "failed",
                    "payload": {
                        "tool_name": tc.name,
                        "summary": tool_result.summary,
                        "data": tool_result.data,
                        "tool_call_id": tc.id,
                    },
                },
            )
            obs = _build_tool_observation(tc.name, tool_result)
            tool_messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": obs}
            )

        # 跳过的 tool_calls 也需要对应的 tool message，否则下一轮 LLM 拒绝接受
        # （OpenAI 协议要求每个 assistant.tool_calls[i] 都有匹配的 tool message）
        for tc, dup_hist, _reason in skipped:
            if dup_hist and dup_hist.get("ok"):
                prev_summary = (dup_hist.get("summary") or "")[:300]
                obs_text = (
                    f"[此次调用被去重，跳过执行] 这与本对话先前在步骤 {dup_hist.get('step')} "
                    f"已成功调用 {tc.name}(同参数) 重复，结果为：{prev_summary}。"
                    "请基于该已有结果继续，不要再发同样的调用。"
                )
            else:
                obs_text = (
                    f"[此次调用被去重，跳过执行] 你在同一批 tool_calls 里对 {tc.name} "
                    "发了两次完全相同参数的调用；保留了第一次，请基于其结果继续。"
                )
            tool_messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": obs_text}
            )

        steps_log.append({"assistant": assistant_msg, "tools": tool_messages})

    # ---- 达到步数上限：用一次普通 chat（不带 tools）强制汇总 ----
    try:
        final_messages = _build_decision_messages()
        final_messages.append(
            {
                "role": "user",
                "content": "[系统] 已达最大步数；请基于以上工具结果直接给出最终中文回复，不要再调任何工具。",
            }
        )
        finish_message = await llm.chat(
            final_messages, temperature=0.2, max_tokens=8192
        )
        finish_message = (
            finish_message or ""
        ).strip() or "已完成部分操作，但达到步数上限。请查看上方工具执行结果。"
    except Exception as e:
        finish_message = f"Agent 循环结束（步数上限），且汇总失败：{e}"

    _notify_chunks.append(finish_message)
    yield AgentLoopEvent("token", finish_message)
    yield AgentLoopEvent("done", "")
    _fire_long_task_notify()
