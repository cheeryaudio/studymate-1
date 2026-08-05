# Agent tool implementations grouped by domain.
from __future__ import annotations

import json
import uuid
from typing import Any

from app.agents.tool_runtime import AgentContext, PlanItem, TaskPlan, ToolResult
from app.agents.tool_specs import TOOL_SPECS
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


_MAX_DELEGATE_DEPTH = 2


async def _tool_delegate_subtask(ctx: AgentContext, args: dict) -> ToolResult:
    """子 agent 委托：开一条独立的 agent_loop 跑这个子任务，捕获事件、回总结。"""
    from app.agents.agent_loop import run_agent_loop

    if ctx.depth >= _MAX_DELEGATE_DEPTH:
        return ToolResult(
            False,
            f"已达委托深度上限（{_MAX_DELEGATE_DEPTH}）；子 agent 不能再 delegate。",
            {"error": "max_delegate_depth", "depth": ctx.depth},
        )

    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return ToolResult(False, "prompt 不能为空。", {"error": "empty_prompt"})
    try:
        max_steps = max(1, min(int(args.get("max_steps") or 12), 20))
    except (TypeError, ValueError):
        max_steps = 12

    # 用一个新的 assistant_message_id 让子 agent 事件可被前端区分（同一会话内）
    child_assistant_id = str(uuid.uuid4())

    # 子 agent 的 depth +1；同一 conversation_id + session + background_tasks 复用
    # 临时把 ctx.depth 暴露给 run_agent_loop 通过 context — 但 run_agent_loop 当前不读 depth。
    # 我们需要在子调用栈里告诉 execute_tool() 当前 depth+1。这通过传 ctx.depth+1 进入新 AgentContext
    # 当 run_agent_loop 的子工具调用又调到 execute_tool 时，会用新的 ctx。
    # run_agent_loop 内部构造 AgentContext 的代码暂时不知道 depth；下方我们做最小侵入:
    # 直接复用 run_agent_loop 但把 prompt 当作 user_message。子调用产生的 tool_call 还是去
    # 原本的 execute_tool，但传入的 ctx 是它自己构造的 depth=0 — 会让递归限制失效。
    # 因此这里用一个临时 patch：把 depth 注入到 conversation_id 是 hack，正经做法是修 agent_loop。
    # 见下面注释：我们额外暴露 ctx.depth via threadlocal-like state（保持简单：直接修 agent_loop）。

    collected_events: list[dict[str, Any]] = []
    finish_message_parts: list[str] = []
    tool_summaries: list[dict[str, Any]] = []
    last_error: str | None = None

    async for ev in run_agent_loop(
        ctx.session,
        conversation_id=ctx.conversation_id,
        assistant_message_id=child_assistant_id,
        user_message=prompt,
        literature_sources=ctx.literature_sources,
        background_tasks=ctx.background_tasks,
        deep=True,
        parent_depth=ctx.depth + 1,
        max_steps_override=max_steps,
    ):
        try:
            evt = {"type": ev.type, "content": ev.content}
        except Exception:
            evt = {"type": "unknown"}
        collected_events.append(evt)
        if ev.type == "tool_call" and isinstance(ev.content, dict):
            payload = ev.content.get("payload") or {}
            tool_summaries.append(
                {
                    "tool": payload.get("tool_name"),
                    "args": payload.get("arguments"),
                    "status": "running",
                }
            )
        elif ev.type == "tool_result" and isinstance(ev.content, dict):
            payload = ev.content.get("payload") or {}
            if tool_summaries:
                tool_summaries[-1]["status"] = ev.content.get("status", "")
                tool_summaries[-1]["summary"] = payload.get("summary", "")
        elif ev.type == "token" and isinstance(ev.content, str):
            finish_message_parts.append(ev.content)
        elif ev.type == "error" and isinstance(ev.content, str):
            last_error = ev.content

    finish_message = "".join(finish_message_parts).strip()
    summary_head = f"子 agent 完成（{len(tool_summaries)} 个工具调用）。" + (
        f" 错误：{last_error}" if last_error else ""
    )
    return ToolResult(
        last_error is None,
        f"{summary_head}\n\n{finish_message}" if finish_message else summary_head,
        {
            "child_assistant_id": child_assistant_id,
            "tool_calls": tool_summaries,
            "finish_message": finish_message,
            "error": last_error,
            "depth": ctx.depth + 1,
        },
    )


async def _tool_run_python(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.python_exec import run_python

    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return ToolResult(False, "code 不能为空。", {"error": "empty_code"})
    try:
        timeout = max(1, min(int(args.get("timeout_seconds") or 10), 60))
    except (TypeError, ValueError):
        timeout = 10
    try:
        memory_mb = max(64, min(int(args.get("memory_mb") or 512), 2048))
    except (TypeError, ValueError):
        memory_mb = 512

    out = await run_python(
        conversation_id=ctx.conversation_id,
        code=code,
        timeout_seconds=timeout,
        memory_mb=memory_mb,
    )

    if out.get("timed_out"):
        head = f"运行超时（>{timeout}s）已 kill。"
    elif out["ok"]:
        head = f"运行成功（exit=0, {out['duration_ms']}ms）。"
    else:
        head = f"运行失败（exit={out['exit_code']}, {out['duration_ms']}ms）。"

    stdout = out.get("stdout", "")
    if stdout:
        head += f"\n--- stdout ---\n{stdout[:1500]}"
        if out.get("stdout_truncated"):
            head += "\n…(stdout 已截断)"
    stderr = out.get("stderr", "")
    if stderr:
        head += f"\n--- stderr ---\n{stderr[:1500]}"
        if out.get("stderr_truncated"):
            head += "\n…(stderr 已截断)"
    if out.get("new_or_changed_files"):
        head += "\n--- 新增/修改文件 ---"
        for f in out["new_or_changed_files"][:10]:
            head += f"\n  {f['kind']} {f['path']} ({f['size']}B)"

    return ToolResult(bool(out["ok"]), head, out)


_VALID_PLAN_STATUSES = {"pending", "in_progress", "completed"}


async def _tool_update_task_plan(ctx: AgentContext, args: dict) -> ToolResult:
    """替换式更新本轮的 task plan。

    Allen 每次调用必须传入**完整**的 items 列表，含每项当前状态。
    我们解析后写入 ctx.task_plan，下一轮 _build_decision_messages 会把它注入到提示。
    """
    # 容错：LLM 偶尔传 todos / tasks / plan / list；按需 fallback。
    items_raw = args.get("items")
    if items_raw is None:
        for alias in ("todos", "tasks", "plan", "list", "steps"):
            if alias in args:
                items_raw = args[alias]
                break
    # 还可能传成 JSON 字符串
    if isinstance(items_raw, str):
        try:
            items_raw = json.loads(items_raw)
        except json.JSONDecodeError:
            return ToolResult(
                False,
                "items 必须是数组，收到字符串但 JSON 解析失败。",
                {"error": "bad_items_str"},
            )
    if not isinstance(items_raw, list):
        return ToolResult(False, "items 必须是数组。", {"error": "bad_items_type"})
    if not items_raw:
        return ToolResult(
            False,
            "items 不能为空；如果想取消 plan，请提交全部 completed 的清单。",
            {"error": "empty_items"},
        )
    if len(items_raw) > 20:
        return ToolResult(
            False,
            f"items 最多 20 项（你给了 {len(items_raw)}）；"
            "这是单次 user 消息的步骤上限。如需更细，把大任务拆成几次对话。",
            {"error": "too_many_items"},
        )

    parsed_items: list[PlanItem] = []
    for i, item in enumerate(items_raw):
        if not isinstance(item, dict):
            return ToolResult(False, f"items[{i}] 必须是对象。", {"error": "bad_item"})
        content = str(item.get("content") or "").strip()
        active = str(item.get("active_form") or "").strip()
        status = str(item.get("status") or "").strip().lower()
        if not content:
            return ToolResult(
                False, f"items[{i}].content 不能为空。", {"error": "missing_content"}
            )
        if not active:
            return ToolResult(
                False,
                f"items[{i}].active_form 不能为空（用户在 UI 上看进度时需要进行时描述）。",
                {"error": "missing_active_form"},
            )
        if status not in _VALID_PLAN_STATUSES:
            return ToolResult(
                False,
                f"items[{i}].status 非法：{status!r}（应为 pending/in_progress/completed）",
                {"error": "bad_status"},
            )
        parsed_items.append(
            PlanItem(content=content, active_form=active, status=status)
        )

    # 同时 in_progress 的项不应该超过 1：聚焦执行
    in_progress_count = sum(1 for it in parsed_items if it.status == "in_progress")
    if in_progress_count > 1:
        return ToolResult(
            False,
            f"同时只能有 1 项处于 in_progress（你标了 {in_progress_count} 项）。"
            "聚焦完成当前的再开始下一项。",
            {"error": "too_many_in_progress"},
        )

    ctx.task_plan = TaskPlan(items=parsed_items, last_updated_step=0)

    pending = sum(1 for it in parsed_items if it.status == "pending")
    completed = sum(1 for it in parsed_items if it.status == "completed")
    summary = (
        f"任务清单已更新：完成 {completed}/{len(parsed_items)}"
        f"（pending={pending}, in_progress={in_progress_count}, completed={completed}）"
    )
    return ToolResult(
        True,
        summary,
        {
            "items": [
                {
                    "content": it.content,
                    "active_form": it.active_form,
                    "status": it.status,
                }
                for it in parsed_items
            ],
            "stats": {
                "total": len(parsed_items),
                "pending": pending,
                "in_progress": in_progress_count,
                "completed": completed,
            },
        },
    )


_VALID_REVIEW_CHECKS = {
    "coverage",
    "fact_grounding",
    "citation_validity",
    "instruction_drift",
    "completion",
}


_REVIEW_CHECK_DETAILS: dict[str, str] = {
    "coverage": (
        "覆盖度：用户原始问题/要求里的每一点是否都被草稿答到了？"
        "有遗漏（如用户问 3 件事但只答了 2 件）→ severity=high。"
    ),
    "fact_grounding": (
        "事实支撑：草稿里每个具体数字、论文标题、ID、引用结论，是否能在本轮已完成的"
        "工具结果（见上下文）里找到出处？任何无出处的事实陈述 → severity=high（幻觉）。"
    ),
    "citation_validity": (
        "引用有效性：草稿里所有 [N] 引用标号，是否对应到 add_document_citation 真实添加过的"
        "引用？空引用、错号、未添加就引用的 → severity=high。"
    ),
    "instruction_drift": (
        "任务漂移：草稿是否答的是用户原始问题？跑题 → severity=medium；"
        "扩展但相关 → low。"
    ),
    "completion": (
        "完成度：如果存在 task_plan，是否全部 completed？还有 pending/in_progress 项却给最终"
        "答复 → severity=high（提早收尾）。"
    ),
}


_REVIEW_SYSTEM_PROMPT = (
    "你是一个**严格的回复审查官**，独立于撰写 agent 之外。"
    "你的任务是：在 agent 把答复发给用户前，找出问题。**不是夸奖写得好**，而是挑刺。"
    "请按要求只输出一个 JSON 对象，不要 markdown 包裹：\n"
    "{\n"
    '  "issues": [\n'
    '    {"check": "<check_id>", "severity": "high|medium|low", '
    '"detail": "<具体问题>", "suggestion": "<如何修复>"}\n'
    "  ],\n"
    '  "verdict": "approve" | "revise" | "block"\n'
    "}\n"
    "verdict 取值含义：\n"
    "  - approve：草稿质量过关，直接发；\n"
    "  - revise：能用但有 medium 级问题，建议小改；\n"
    "  - block：有 high 级问题，必须修后才能发。\n"
    "没有问题就返回 issues=[] 且 verdict=approve。"
)


def _short_tool_history(ctx: AgentContext) -> str:
    """从 conversation 表里抓不出 step 级 tool_calls；这里用 task_plan + user_message 提供
    最低限度的上下文给 reviewer。详细 tool 历史在 reviewer prompt 里以"agent 自报"形式塞进去。
    """
    parts: list[str] = []
    if ctx.task_plan and ctx.task_plan.items:
        parts.append("【当前 task_plan】")
        for it in ctx.task_plan.items:
            parts.append(f"  - [{it.status}] {it.content}")
    return "\n".join(parts) if parts else "（本轮没有 task_plan）"


async def _tool_self_review(ctx: AgentContext, args: dict) -> ToolResult:
    """让独立 reviewer LLM 检查 agent 的最终答复草稿。"""
    draft = str(args.get("draft_reply") or "").strip()
    if not draft:
        return ToolResult(
            False,
            "draft_reply 不能为空；请把要发给用户的草稿完整传入。",
            {"error": "missing_draft"},
        )
    if len(draft) > 8000:
        return ToolResult(
            False,
            f"draft_reply 长度 {len(draft)} 超过 8000 字上限；过长的答复请先精简再 review。",
            {"error": "draft_too_long"},
        )

    checks_raw = args.get("checks")
    if checks_raw is None or not isinstance(checks_raw, list) or not checks_raw:
        checks = ["coverage", "fact_grounding"]
    else:
        checks = []
        for c in checks_raw:
            v = str(c).strip().lower()
            if v in _VALID_REVIEW_CHECKS and v not in checks:
                checks.append(v)
        if not checks:
            checks = ["coverage", "fact_grounding"]

    plan_snapshot = _short_tool_history(ctx)
    check_lines = "\n".join(f"- {c}: {_REVIEW_CHECK_DETAILS[c]}" for c in checks)

    reviewer_messages: list[dict[str, Any]] = [
        {"role": "system", "content": _REVIEW_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"【用户原始问题】\n{ctx.user_message}\n\n"
                f"{plan_snapshot}\n\n"
                f"【agent 草拟的最终答复】\n{draft}\n\n"
                f"【要检查的维度】\n{check_lines}\n\n"
                "请输出 JSON。"
            ),
        },
    ]

    try:
        from app.providers.registry import get_llm_provider as _get_llm

        llm = _get_llm()
        # 8192：mimo 的 reasoning_content 与 content 共享预算，长 draft + reasoning 极易被截
        raw = await llm.chat(reviewer_messages, temperature=0.1, max_tokens=8192)
    except Exception as e:
        logger.warning("[self_review] reviewer LLM 调用失败：%s", e)
        return ToolResult(
            False,
            f"reviewer LLM 调用失败：{e}。如确认草稿无误可直接 finish；否则可重试。",
            {"error": str(e)},
        )

    # 容错 parse：去除可能的 markdown 围栏 / 前后噪声
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        # 去掉 ```json 或 ``` 围栏
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    # 抓第一个 {...} 块（防止前后有多余文本）
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        cleaned = cleaned[start : end + 1]

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.warning(
            "[self_review] reviewer 输出非合法 JSON：%s ; raw=%r", e, raw[:300]
        )
        return ToolResult(
            False,
            "reviewer 输出无法解析为 JSON。请基于你已有的工具结果谨慎判断是否可 finish，"
            "或重试 self_review。",
            {"error": "bad_reviewer_json", "raw": raw[:500]},
        )

    issues_raw = parsed.get("issues") or []
    if not isinstance(issues_raw, list):
        issues_raw = []
    issues: list[dict[str, Any]] = []
    high_count = medium_count = low_count = 0
    for it in issues_raw:
        if not isinstance(it, dict):
            continue
        sev = str(it.get("severity") or "low").strip().lower()
        if sev not in ("high", "medium", "low"):
            sev = "low"
        if sev == "high":
            high_count += 1
        elif sev == "medium":
            medium_count += 1
        else:
            low_count += 1
        issues.append(
            {
                "check": str(it.get("check") or "").strip() or "unspecified",
                "severity": sev,
                "detail": str(it.get("detail") or "").strip(),
                "suggestion": str(it.get("suggestion") or "").strip(),
            }
        )

    verdict = str(parsed.get("verdict") or "approve").strip().lower()
    if verdict not in ("approve", "revise", "block"):
        # 容错：根据 issue 严重度推断
        if high_count > 0:
            verdict = "block"
        elif medium_count > 0:
            verdict = "revise"
        else:
            verdict = "approve"

    if verdict == "approve" and not issues:
        summary = (
            "self-review 通过（approve，无 issues）。可以直接 finish 把草稿发给用户。"
        )
    elif verdict == "approve":
        summary = (
            f"self-review 通过（approve），但有 {len(issues)} 条建议"
            f"（low={low_count}）；可视情况采纳后 finish。"
        )
    elif verdict == "revise":
        summary = (
            f"self-review 建议小改（revise）：{high_count} high / {medium_count} medium / "
            f"{low_count} low。建议根据 issues 修订后再 finish；**不要再次调用 self_review**。"
        )
    else:  # block
        summary = (
            f"self-review 拦截（block）：{high_count} high / {medium_count} medium / "
            f"{low_count} low。必须修复 high 级问题才能 finish；不要再次 self_review，"
            "直接基于 issues 改草稿。"
        )

    return ToolResult(
        True,
        summary,
        {
            "verdict": verdict,
            "issues": issues,
            "checks_applied": checks,
            "stats": {
                "total": len(issues),
                "high": high_count,
                "medium": medium_count,
                "low": low_count,
            },
        },
    )


_MAX_USER_SKILLS = 50


_MAX_PRIORITY_FOR_AGENT = 5


async def _tool_list_skills(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.skill_loader import list_agent_skills

    source = str(args.get("source") or "all").strip().lower()
    if source not in ("all", "builtin", "user"):
        return ToolResult(False, f"source 非法：{source}", {"error": "bad_source"})

    skills = list_agent_skills()
    items: list[dict[str, Any]] = []
    for s in skills:
        if source != "all" and s.source != source:
            continue
        items.append(
            {
                "skill_id": s.skill_id,
                "name": s.name,
                "description": s.description,
                "source": s.source,
                "priority": s.priority,
                "triggers": list(s.triggers)[:8],
                "playbook_tools": [step.tool for step in s.playbook],
            }
        )
    return ToolResult(
        True,
        f"共 {len(items)} 条 skill（source={source}）。",
        {"skills": items, "total": len(items)},
    )


async def _tool_create_or_update_skill(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.skill_loader import (
        list_agent_skills,
        render_skill_markdown,
        save_user_skill,
        validate_skill_id,
    )

    raw_id = str(args.get("skill_id") or "").strip()
    if not raw_id:
        return ToolResult(False, "缺少 skill_id。", {"error": "missing_skill_id"})
    try:
        sid = validate_skill_id(raw_id)
    except ValueError as e:
        return ToolResult(False, str(e), {"error": "invalid_skill_id"})

    name = str(args.get("name") or "").strip()
    if not name:
        return ToolResult(False, "缺少 name。", {"error": "missing_name"})

    description = str(args.get("description") or "").strip()
    if not description:
        return ToolResult(
            False,
            "缺少 description；请用一句话说明该 skill 做什么。",
            {"error": "missing_description"},
        )

    # priority 上限：自建 skill 不应压过 builtin
    try:
        priority = int(args.get("priority") or 0)
    except (TypeError, ValueError):
        return ToolResult(False, "priority 必须是整数。", {"error": "bad_priority"})
    if priority < 0 or priority > _MAX_PRIORITY_FOR_AGENT:
        return ToolResult(
            False,
            f"priority 范围 0-{_MAX_PRIORITY_FOR_AGENT}；不要给自建 skill 设高优先级压过 builtin。",
            {"error": "priority_out_of_range"},
        )

    triggers_raw = args.get("triggers") or []
    if not isinstance(triggers_raw, list):
        return ToolResult(
            False, "triggers 必须是字符串数组。", {"error": "bad_triggers"}
        )
    triggers = [str(t).strip() for t in triggers_raw if str(t).strip()]

    patterns_raw = args.get("patterns") or []
    if not isinstance(patterns_raw, list):
        return ToolResult(
            False, "patterns 必须是字符串数组。", {"error": "bad_patterns"}
        )
    patterns: list[str] = []
    import re as _re

    for p in patterns_raw:
        s = str(p).strip()
        if not s:
            continue
        try:
            _re.compile(s)
        except _re.error as e:
            return ToolResult(
                False,
                f"patterns 中存在非法正则 {s!r}: {e}",
                {"error": "bad_regex"},
            )
        patterns.append(s)

    if not triggers and not patterns:
        return ToolResult(
            False,
            "triggers 与 patterns 至少要填一项，否则技能永远不会被命中。",
            {"error": "no_match_signal"},
        )

    playbook_raw = args.get("playbook") or []
    if not isinstance(playbook_raw, list):
        return ToolResult(False, "playbook 必须是数组。", {"error": "bad_playbook"})

    # 工具白名单：当前注册的所有 tool name 集合
    known_tools = {spec["name"] for spec in TOOL_SPECS}
    # 自建 skill 的 playbook 不允许嵌套自己（防递归造 skill）
    forbidden_in_playbook = {"create_or_update_skill", "delegate_subtask"}

    playbook: list[dict[str, Any]] = []
    for i, step in enumerate(playbook_raw):
        if not isinstance(step, dict):
            return ToolResult(
                False, f"playbook[{i}] 必须是对象。", {"error": "bad_step"}
            )
        tool = str(step.get("tool") or "").strip()
        if not tool:
            return ToolResult(
                False, f"playbook[{i}].tool 不能为空。", {"error": "missing_tool"}
            )
        if tool not in known_tools:
            return ToolResult(
                False,
                f"playbook[{i}].tool={tool!r} 不在已注册工具列表中。",
                {"error": "unknown_tool_in_playbook"},
            )
        if tool in forbidden_in_playbook:
            return ToolResult(
                False,
                f"playbook 中不允许调用 {tool}（防止递归/嵌套）。",
                {"error": "forbidden_tool_in_playbook"},
            )
        step_args = step.get("args") or {}
        if not isinstance(step_args, dict):
            return ToolResult(
                False,
                f"playbook[{i}].args 必须是对象。",
                {"error": "bad_step_args"},
            )
        playbook.append({"tool": tool, "args": step_args})

    finish_from = str(args.get("finish_from") or "llm_once").strip().lower()
    if finish_from not in ("last_tool", "compose", "template", "llm_once"):
        return ToolResult(
            False,
            f"finish_from 非法：{finish_from}",
            {"error": "bad_finish_from"},
        )
    finish_template = str(args.get("finish_template") or "")
    body = str(args.get("body") or "")

    # 不允许覆盖同 id 的 builtin（语义上 builtin 只读）；用户 skill 可被自身更新
    existing_skills = list_agent_skills()
    existing_by_id = {s.skill_id: s for s in existing_skills}
    if sid in existing_by_id and existing_by_id[sid].source == "builtin":
        return ToolResult(
            False,
            f"skill_id={sid} 已是内置 skill（只读）。请换一个 skill_id（例如加 -v2 后缀）。",
            {"error": "builtin_readonly"},
        )

    # 用户 skill 数量上限
    user_skill_count = sum(1 for s in existing_skills if s.source == "user")
    is_update = sid in existing_by_id and existing_by_id[sid].source == "user"
    if not is_update and user_skill_count >= _MAX_USER_SKILLS:
        return ToolResult(
            False,
            f"自建 skill 已达上限 {_MAX_USER_SKILLS} 条。请先在 /skills 页面清理后再建。",
            {"error": "user_skill_quota_exceeded"},
        )

    md = render_skill_markdown(
        name=name,
        description=description,
        triggers=triggers,
        patterns=patterns,
        priority=priority,
        playbook=playbook,
        finish_from=finish_from,
        finish_template=finish_template,
        body=body,
    )
    try:
        save_user_skill(sid, md)
    except Exception as e:
        return ToolResult(False, f"写入 skill 失败：{e}", {"error": str(e)})

    action = "已更新" if is_update else "已创建"
    return ToolResult(
        True,
        (
            f"{action}自建 skill「{name}」（skill_id={sid}）。"
            f"以后命中 triggers={triggers[:3]} 等关键词时会按 {len(playbook)} 步 playbook 自动执行。"
            "用户可在 /skills 页面查看、编辑或删除。"
        ),
        {
            "skill_id": sid,
            "name": name,
            "action": "updated" if is_update else "created",
            "playbook_steps": len(playbook),
            "triggers": triggers,
        },
    )


async def _tool_mcp_call(
    ctx: AgentContext, name: str, args: dict[str, Any]
) -> ToolResult:
    """所有 mcp__ 前缀的工具调用进这里；委派到 MCPManager。"""
    try:
        from app.agents.mcp_client import get_mcp_manager

        mgr = get_mcp_manager()
        if not mgr.started:
            return ToolResult(
                False,
                f"MCP 未启用（mcp.json 不存在或启动失败）；无法调用 {name}。",
                {"error": "mcp_not_started"},
            )
        result = await mgr.call(name, args or {})
    except ValueError as e:
        return ToolResult(False, f"MCP 工具不可用：{e}", {"error": str(e)})
    except Exception as e:
        logger.exception("[mcp] 调用 %s 失败", name)
        return ToolResult(False, f"MCP 工具失败：{e}", {"error": str(e)})

    ok = bool(result.get("ok", True))
    text = str(result.get("text") or "")
    summary = (
        text[:300] + ("…" if len(text) > 300 else "") if text else f"({name} 无输出)"
    )
    return ToolResult(
        ok,
        summary if ok else f"MCP 工具失败：{summary}",
        {"text": text, "tool_name": name, "ok": ok},
    )


HANDLERS: dict[str, Any] = {
    "run_python": _tool_run_python,
    "delegate_subtask": _tool_delegate_subtask,
    "update_task_plan": _tool_update_task_plan,
    "self_review": _tool_self_review,
    "list_skills": _tool_list_skills,
    "create_or_update_skill": _tool_create_or_update_skill,
}
