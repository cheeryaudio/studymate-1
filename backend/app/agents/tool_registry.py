# 轻量工具注册表：供 Plan 模式拆步（build_plan_steps）使用。
# Ask/Agent 实际工具在 agent_executor.TOOL_SPECS + agent_loop，不在此 registry 执行。

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    requires_confirmation: bool
    handler: ToolHandler | None = None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, AgentTool] = {}

    def register(self, tool: AgentTool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> AgentTool | None:
        return self._tools.get(name)

    def list_tools(self) -> list[AgentTool]:
        return list(self._tools.values())


def create_default_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for tool in (
        AgentTool("ask_rag", "基于本地文献库 RAG 回答问题", False),
        AgentTool("general_chat", "一般对话，不查文献库、不联网检索", False),
        AgentTool("prepare_download_candidates", "搜索论文并生成下载前候选列表", False),
        AgentTool("confirm_downloads", "确认后为候选论文创建下载任务", True),
        AgentTool("analyze_paper", "对已下载论文进行相关性分析", False),
        AgentTool("preprocess_paper", "预处理论文并准备向量化", False),
        AgentTool("vectorize_paper", "将论文分块写入向量库", False),
        AgentTool("extract_graph", "从论文中抽取知识图谱实体关系", True),
        AgentTool("delete_paper", "从文献库永久删除指定文献", True),
        AgentTool("delete_papers", "批量永久删除多篇文献", True),
        AgentTool("research_suggest_angles", "基于文献库给出研究切入点建议", False),
        AgentTool("summarize_library", "总结当前已入库文献库", False),
    ):
        registry.register(tool)
    return registry


def _wants_local_library(text: str) -> bool:
    return any(
        k in text
        for k in (
            "文献库",
            "本地库",
            "本地文献",
            "已入库",
            "已下载",
            "库里",
            "我们的库",
            "我们库",
            "论文库",
            "库中",
            "库内",
            "我的文献",
            "手头文献",
            "已有文献",
            "vectorized",
            "向量化",
            "入库",
        )
    )


def _wants_external_literature_search(text: str) -> bool:
    """联网检索新论文（非查本地库）。"""
    has_paper = any(
        k in text for k in ("论文", "文章", "paper", "papers", "article", "articles")
    )
    wants_download = any(k in text for k in ("下载", "download"))
    wants_search = any(k in text for k in ("找", "搜索", "检索", "find", "search"))
    if not (has_paper and (wants_download or wants_search)):
        return False
    if _wants_local_library(text):
        return False
    if any(
        k in text
        for k in ("arxiv", "pubmed", "semantic", "网上", "联网", "新论文", "外部")
    ):
        return True
    # 仅「找/搜索论文」且无本地库语境 → 默认走外部检索
    return True


def route_tool(message: str, mode: str) -> str:
    text = message.lower()
    if _wants_local_library(text):
        if any(
            k in text
            for k in (
                "总结文献库",
                "文献库总结",
                "summarize library",
                "库里有啥",
                "有哪些文献",
            )
        ):
            return "summarize_library"
        if any(
            k in text
            for k in ("研究切入", "研究方向", "设计实验", "hypothesis", "experiment")
        ):
            return "research_suggest_angles"
        return "ask_rag"
    if _wants_external_literature_search(text):
        return "prepare_download_candidates"
    if any(k in text for k in ("图谱", "graph", "实体", "关系")):
        return "extract_graph"
    if any(
        k in text
        for k in ("研究切入", "研究方向", "设计实验", "hypothesis", "experiment")
    ):
        return "research_suggest_angles"
    if any(k in text for k in ("总结文献库", "文献库总结", "summarize library")):
        return "summarize_library"
    if any(k in text for k in ("分析论文", "analyze paper")):
        return "analyze_paper"
    if mode == "agent" and re.search(r"\b(vectorize|embed)\b|向量化", text):
        return "vectorize_paper"
    return "ask_rag"


def build_plan_steps(message: str, tool_name: str) -> list[dict[str, Any]]:
    if tool_name == "prepare_download_candidates":
        return [
            {
                "id": "understand",
                "title": "理解检索目标与数量",
                "detail": "从用户需求中提取论文主题、数量和检索关键词。",
                "status": "pending",
                "tool_name": None,
                "requires_confirmation": False,
            },
            {
                "id": "search",
                "title": "搜索候选论文",
                "detail": "调用论文检索工具生成候选列表，但暂不下载。",
                "status": "pending",
                "tool_name": "prepare_download_candidates",
                "requires_confirmation": False,
            },
            {
                "id": "confirm",
                "title": "确认下载范围",
                "detail": "用户取消不需要的论文后，再确认下载剩余论文。",
                "status": "pending",
                "tool_name": "confirm_downloads",
                "requires_confirmation": True,
            },
        ]
    if tool_name == "research_suggest_angles":
        return [
            {
                "id": "retrieve",
                "title": "检索相关文献上下文",
                "detail": "从本地向量库获取与主题相关的文献片段。",
                "status": "pending",
                "tool_name": "ask_rag",
                "requires_confirmation": False,
            },
            {
                "id": "suggest",
                "title": "生成研究切入点",
                "detail": "基于检索内容给出可执行的研究方向建议。",
                "status": "pending",
                "tool_name": "research_suggest_angles",
                "requires_confirmation": False,
            },
        ]
    return [
        {
            "id": "answer",
            "title": "理解问题并回答",
            "detail": "基于已有文献库和通用知识生成回复。",
            "status": "pending",
            "tool_name": tool_name,
            "requires_confirmation": False,
        }
    ]
