"""Agent 行为回归 cases。

设计哲学：
- 每个 case 是一个**独立的 user 请求**（独立 conversation），覆盖一种典型场景
- 断言聚焦"该出现什么、不该出现什么"，不强求最终文本的精确措辞（LLM 输出有方差）
- LLM 不稳定？多数 case 包含一个"宽松兜底"断言（如 final_min_length），降低误报率
"""
from __future__ import annotations

import base64

from evals.assertions import (
    final_contains,
    final_contains_any,
    final_min_length,
    has_any_tool_call,
    has_dedup_skip,
    has_tool_call,
    no_errors,
    no_tool_call,
    parallel_in_some_step,
    tool_call_count,
    tool_result_data_has_key,
)
from evals.types import EvalCase


# 一个最小的合法 PNG（1×1 透明像素）；图小但能让 vision LLM 接受 schema 校验。
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
_TINY_DATA_URL = f"data:image/png;base64,{_TINY_PNG_B64}"


CASES: list[EvalCase] = [
    # ---------------- 基础：单工具调用 ----------------
    EvalCase(
        id="basic-lib-overview",
        name="基础：库统计应触发 get_library_overview 并答出数字",
        user_message="今天文献库一共有多少篇？",
        assertions=[
            no_errors(),
            has_tool_call("get_library_overview", status="success"),
            final_contains_any("篇", "文献", "向量化"),
        ],
    ),
    EvalCase(
        id="basic-list-recent",
        name="基础：列最近 N 篇应调列表类工具",
        user_message="列出最近 5 篇文献的标题。",
        assertions=[
            no_errors(),
            # list_papers / get_library_overview 都能拿到 recent_titles；Allen 任一即可
            has_any_tool_call("list_papers", "get_library_overview"),
            final_min_length(80),
        ],
    ),
    EvalCase(
        id="basic-greeting",
        name="基础：闲聊问候不应触发任何工具调用",
        user_message="你好，简单介绍下你自己。",
        assertions=[
            no_errors(),
            tool_call_count("get_library_overview", min_count=0, max_count=0),
            tool_call_count("list_papers", min_count=0, max_count=0),
            tool_call_count("update_task_plan", min_count=0, max_count=0),
            tool_call_count("self_review", min_count=0, max_count=0),
            final_min_length(40),
        ],
    ),
    # ---------------- 并行工具调用 ----------------
    EvalCase(
        id="parallel-multi-tools",
        name="并行：三件无依赖的事应在同一 step 并行",
        user_message=(
            "同时帮我做三件事，它们彼此不依赖："
            "1) 查文献库统计 "
            "2) 列最近 5 篇文献 "
            "3) 读出当前 RAG 设置。"
            "并行调即可，不要建 TODO 清单。"
        ),
        assertions=[
            no_errors(),
            has_tool_call("get_library_overview"),
            has_tool_call("list_papers"),
            has_tool_call("read_current_config"),
            parallel_in_some_step(min_count=2),
            final_min_length(120),
        ],
    ),
    # ---------------- 去重 ----------------
    # Allen 听话不调第二次也是正确行为，所以这里只要求：
    #   (a) 工具至少调一次 + (b) 总调用次数被限制 ≤ 1，或 (c) 出现 skipped_duplicate 事件
    # 用 tool_call_count 上限 1 验证"要么 Allen 自觉单调，要么系统拦截"
    EvalCase(
        id="dedup-no-rerun",
        name="去重：明示让 Allen 跑两次同样工具应只跑一次（自觉或系统拦截）",
        user_message=(
            "我想确认下文献库现在的总数。"
            "请先调一次 get_library_overview 看下，"
            "然后**再调一次完全一样的 get_library_overview 复核**，告诉我结果。"
        ),
        assertions=[
            no_errors(),
            has_tool_call("get_library_overview"),
            # 实际执行的不应该超过 1 次（去重或 LLM 自觉）；同 args 的重复执行算 fail
            tool_call_count("get_library_overview", min_count=1, max_count=1),
        ],
    ),
    # ---------------- Plan ----------------
    EvalCase(
        id="plan-multi-step",
        name="Plan：4 步顺序任务应建 TODO 清单",
        user_message=(
            "请按顺序帮我做 4 步：(1) 查文献库统计 "
            "(2) 列最近 5 篇 "
            "(3) 看其中第 1 篇的详情 "
            "(4) 写一段对这批文献整体方向的总结。"
            "请按 system 提示先建 TODO 清单再开始。"
        ),
        assertions=[
            no_errors(),
            has_tool_call("update_task_plan", status="success"),
            tool_call_count("update_task_plan", min_count=2),  # 建 + 至少更新一次
            tool_result_data_has_key("update_task_plan", "items"),
            final_min_length(150),
        ],
        timeout_seconds=240,
        expensive=True,
    ),
    # ---------------- self_review ----------------
    # 已知问题（待修）：本 case 偶发 sqlite3.IntegrityError 触发 agent_tasks.id 唯一约束冲突，
    # 怀疑跟 update_task_plan + self_review 并发写 agent_interaction 表有 race；标 expensive。
    # 该 case 主要验证 self_review verdict 字段，不强求 final_text 字数。
    EvalCase(
        id="self-review-writing",
        name="Self-review：写综述前应自我审查",
        user_message=(
            "请写一段 300 字左右的小综述：主题「向量检索 vs 知识图谱 各自的优劣」。"
            "在给我最终版之前**先调用 self_review 工具自查质量**，"
            "如果 verdict 是 approve 就直接发给我，不要为了 review 而再次 review。"
        ),
        assertions=[
            no_errors(),
            has_tool_call("self_review", status="success"),
            tool_result_data_has_key("self_review", "verdict"),
            # final_min_length 放宽到 100 字（reviewer 可能 block 导致 Allen 重写时间不够）
            final_min_length(100),
        ],
        timeout_seconds=300,
        expensive=True,
    ),
    # ---------------- skill ----------------
    EvalCase(
        id="skill-list",
        name="Skill：让 Allen 看现有 skill 列表",
        user_message="先用 list_skills 看下我们有哪些预设技能，然后告诉我有几条 builtin。",
        assertions=[
            no_errors(),
            has_tool_call("list_skills", status="success"),
            tool_result_data_has_key("list_skills", "skills"),
            # 不强求精确措辞：内置 / builtin / 预设 任一关键词出现即可
            final_contains_any("builtin", "内置", "预设技能", "系统内"),
        ],
    ),
    # ---------------- Vision ----------------
    EvalCase(
        id="vision-no-multimodal-hint",
        name="Vision（未配多模态）：附图应返回友好中文提示",
        user_message="这张图是什么？描述一下。",
        images=[_TINY_DATA_URL],
        skip_if=lambda env: (
            bool(env.get("multimodal_ready")),
            "multimodal 已配置，本 case 仅校验未配置时的友好提示路径",
        ),
        assertions=[
            no_errors(),
            final_contains_any(
                "多模态",
                "MULTIMODAL",
                "vision",
                "图像识别",
                "设置",
            ),
        ],
    ),
    # ---------------- MCP ----------------
    # 仅在配 mcp.json 且含 demo server 时跑（启动期会把 mcp__demo__* 工具
    # 合并到 TOOL_SPECS）。当 demo 未配时跳过。
    EvalCase(
        id="mcp-demo-echo",
        name="MCP：Allen 应能调到 mcp__demo__echo 并把回声带回",
        user_message=(
            "请调用 mcp__demo__echo 工具，参数 text=\"mcp eval ping\"。"
            "拿到结果后把它原样写在回复里。"
        ),
        assertions=[
            no_errors(),
            has_tool_call("mcp__demo__echo", status="success"),
            final_contains("mcp eval ping"),
        ],
        skip_if=lambda env: (
            False,  # 暂不动态探测 MCP 状态；MCP 默认启用 demo 即可跑
            "demo MCP server 未启用时本 case 会 fail",
        ),
    ),
    EvalCase(
        id="vision-with-multimodal",
        name="Vision（已配多模态）：附图后应得到非空回复",
        user_message="简单描述这张图（一句话即可）。",
        images=[_TINY_DATA_URL],
        skip_if=lambda env: (
            not bool(env.get("multimodal_ready")),
            "未配 MULTIMODAL_* 配置，跳过 vision 真实链路",
        ),
        assertions=[
            no_errors(),
            final_min_length(10),
        ],
    ),
]


__all__ = ["CASES"]
