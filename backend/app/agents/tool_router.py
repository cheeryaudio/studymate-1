# LLM 工具路由器：用模型理解意图并选择工具（类似 Claude Code / Codex 的 tool use 决策层）。
# 关键词 route_tool 仅作离线回退（hybrid 模式）。
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from app.agents.identity_loader import agent_router_preamble
from app.agents.tool_registry import create_default_tool_registry, route_tool
from app.config import get_settings, llm_is_ready
from app.providers import get_llm_provider
from app.utils.logger import get_logger

logger = get_logger(__name__)

RouterMethod = Literal["llm", "keyword", "keyword_fallback"]

# 路由器可选工具（须与 chat.py 分支处理一致）
ROUTER_TOOL_IDS = frozenset(
    {
        "ask_rag",
        "prepare_download_candidates",
        "summarize_library",
        "research_suggest_angles",
        "general_chat",
        "extract_graph",
        "analyze_paper",
        "preprocess_paper",
        "vectorize_paper",
    }
)

_ROUTER_SYSTEM = agent_router_preamble() + """

根据用户消息选择恰好一个工具 ID。

输出格式（仅一行 JSON，无 markdown）：
{"tool":"<工具ID>","reason":"<一句中文说明为何选此工具>","confidence":0.0到1.0}

工具清单：
- ask_rag：查询用户【已下载/已向量化】的本地文献库（有没有某主题、根据库内论文作答、对比库内文献等）
- prepare_download_candidates：从 arXiv/PubMed 等【外网】检索【新】论文并生成下载候选（用户要搜新文献、下载、找最新论文）
- summarize_library：概括/盘点整个本地文献库有哪些文献
- research_suggest_angles：基于本地库内文献给研究方向、实验设计建议
- general_chat：与本地文献库无关的一般问答（软件用法、概念科普、闲聊）；不查库、不外搜
- extract_graph：从论文抽取知识图谱实体关系（用户明确提到图谱/实体/关系）
- analyze_paper：分析单篇已下载论文的相关性/要点
- preprocess_paper / vectorize_paper：对文献做预处理或向量化（用户明确要求）

决策要点：
1. 「库里有没有」「本地文献」「我们库」→ ask_rag（不是外网 PubMed）
2. 「找新论文」「下载」「arxiv 搜索」且非仅查本地 → prepare_download_candidates
3. 问系统功能、定义、与库无关 → general_chat
4. 不确定时：与文献内容相关优先 ask_rag；明显要新文献才 prepare_download_candidates
"""


@dataclass(frozen=True)
class ToolRouteDecision:
    tool: str
    method: RouterMethod
    reason: str | None = None
    confidence: float | None = None


def _parse_router_json(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    # 去掉 ```json 包裹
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


async def resolve_tool(
    message: str,
    mode: str,
    *,
    library_stats: dict[str, int] | None = None,
) -> ToolRouteDecision:
    """
    解析用户意图并选择工具。
    CHAT_TOOL_ROUTER=keyword 时仅用关键词；llm 时仅用模型；hybrid 时 LLM 失败则回退关键词。
    """
    keyword_tool = route_tool(message, mode)
    router_mode = (get_settings().CHAT_TOOL_ROUTER or "hybrid").strip().lower()
    if router_mode not in ("keyword", "llm", "hybrid"):
        router_mode = "hybrid"

    if router_mode == "keyword":
        return ToolRouteDecision(keyword_tool, "keyword", "关键词路由")

    if not llm_is_ready(get_settings()):
        return ToolRouteDecision(keyword_tool, "keyword_fallback", "LLM 未配置，使用关键词路由")

    stats = library_stats or {}
    user_block = (
        f"用户消息：{message.strip()}\n"
        f"对话模式：{mode}\n"
        f"文献库统计：共 {stats.get('total', 0)} 篇，"
        f"已向量化 {stats.get('vectorized', 0)} 篇，"
        f"待处理 {stats.get('pending_pipeline', 0)} 篇。\n"
        "请输出 JSON。"
    )
    try:
        llm = get_llm_provider()
        text = await llm.chat(
            [
                {"role": "system", "content": _ROUTER_SYSTEM},
                {"role": "user", "content": user_block},
            ],
            temperature=0,
            max_tokens=200,
        )
        parsed = _parse_router_json(text)
        if parsed:
            tool = str(parsed.get("tool") or "").strip()
            if tool in ROUTER_TOOL_IDS:
                conf = parsed.get("confidence")
                confidence = float(conf) if isinstance(conf, (int, float)) else None
                reason = str(parsed.get("reason") or "").strip() or None
                logger.info(
                    "[tool_router] llm chose tool=%s confidence=%s reason=%s",
                    tool,
                    confidence,
                    reason,
                )
                return ToolRouteDecision(tool, "llm", reason, confidence)
        logger.warning("[tool_router] invalid llm output: %s", (text or "")[:300])
    except Exception as e:
        logger.warning("[tool_router] llm routing failed: %s", e)
        if router_mode == "llm":
            return ToolRouteDecision(
                keyword_tool, "keyword_fallback", f"LLM 路由失败: {e}"
            )

    return ToolRouteDecision(keyword_tool, "keyword_fallback", "已回退关键词路由")


def list_router_tools_for_debug() -> list[dict[str, str]]:
    reg = create_default_tool_registry()
    return [
        {"name": t.name, "description": t.description}
        for t in reg.list_tools()
    ]
