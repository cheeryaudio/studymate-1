"""工具分组与渐进披露（progressive disclosure）。

问题：`agent_loop` 此前无条件把全部 TOOL_SPECS（83 个工具 / 约 33k JSON 字符 /
≈15k tokens）塞进每一次 chat.completions 的 tools 参数。普通模式 max_steps=8、
deep 模式 30（上限 60），意味着**单轮对话仅工具 schema 就要重复发送 120k–450k token**。
除了钱，更致命的是选择精度：让模型在 83 个候选里挑一个，误选率显著高于在十几个里挑。

方案：把工具按域切成若干组，第 0 步只暴露「高频基础工具 + 一个 load_toolset 元工具」。
模型需要别的能力时自己 load_toolset(group)，该组 schema 才注入，且**在本轮后续步骤中保持可用**
（sticky，累积生效）。实测基础集 ≈2k tokens，比全量省 85%+。

三条稳健性设计（避免"省了 token 但把 agent 弄瘸"）：
1. **意图预加载**：根据用户消息关键词先激活明显相关的组，常见流程一步都不多花。
2. **自动激活兜底**：模型若直接调用了未暴露的工具（凭记忆/历史上下文），不报错——
   自动激活其所属组并照常执行，只记一条日志。渐进披露对模型是提示，不是牢笼。
3. **可一键回退**：settings.CHAT_AGENT_TOOL_DISCLOSURE = "full" 恢复旧行为。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.utils.logger import get_logger

logger = get_logger(__name__)

LOAD_TOOLSET_NAME = "load_toolset"

#: 第 0 步就暴露的基础工具。取自真实使用分布：对话主路径 = 问库 / 外搜 / 看某篇 /
#: 贴链接 / 建清单。这几个之外的都值得让模型多花一步显式声明意图。
BASE_TOOLS: frozenset[str] = frozenset(
    {
        "get_library_overview",
        "list_papers",
        "get_paper_detail",
        "query_library_rag",
        "search_external_papers",
        "confirm_pending_downloads",
        "web_search",
        "fetch_url",
        "update_task_plan",
        "self_review",
        "remember",
        "get_current_time",
    }
)


@dataclass(frozen=True)
class ToolGroup:
    group_id: str
    label: str
    description: str
    tools: frozenset[str]
    #: 命中任一关键词即预加载该组（小写匹配用户消息）
    hints: tuple[str, ...] = ()


TOOL_GROUPS: tuple[ToolGroup, ...] = (
    ToolGroup(
        "library",
        "文献库检索与管理",
        "在本地文献库里做元数据检索、找相似/相关文献、读全文、改元数据、删除文献、调 RAG 参数",
        frozenset(
            {
                "search_local_library",
                "find_papers_by_entities",
                "find_similar_papers",
                "search_within_paper",
                "get_paper_text",
                "list_pending_papers",
                "update_paper_metadata",
                "force_paper_status",
                "delete_paper",
                "delete_papers",
                "set_rag_top_k",
                "summarize_library",
            }
        ),
        ("全文", "原文", "相似", "删除", "删掉", "元数据", "盘点", "库里都有", "top_k"),
    ),
    ToolGroup(
        "acquire",
        "外部获取与下载流水线",
        "排队下载、等待下载/解析流水线、换源重试、从 URL 导入、查某篇的任务状态",
        frozenset(
            {
                "queue_paper_download",
                "wait_for_paper_pipeline",
                "import_paper_from_url",
                "find_alternative_source",
                "replace_paper_url_and_retry",
                "run_fulltext_search_pipeline",
                "ingest_paper",
                "get_paper_tasks",
            }
        ),
        (
            "下载",
            "下完",
            "pdf",
            "导入",
            "入库",
            "换源",
            "重试",
            "arxiv",
            "doi",
            "怎么样了",
        ),
    ),
    ToolGroup(
        "analyze",
        "论文分析与研究建议",
        "分析单篇论文的相关性/要点，基于库内文献给研究方向与实验设计建议",
        frozenset({"analyze_paper", "suggest_research_angles"}),
        ("分析", "研究方向", "研究空白", "实验设计", "建议", "选题"),
    ),
    ToolGroup(
        "graph",
        "知识图谱",
        "抽取论文实体关系、读图谱数据、合并/删除实体",
        frozenset(
            {
                "extract_knowledge_graph",
                "get_graph_data",
                "merge_graph_entities",
                "delete_graph_entity",
            }
        ),
        ("图谱", "实体", "关系网", "知识图"),
    ),
    ToolGroup(
        "topics",
        "主题分类",
        "建主题、把论文归到主题、自动分类、聚类打标签",
        frozenset(
            {
                "list_topics",
                "create_topic",
                "assign_paper_to_topic",
                "auto_classify_paper",
                "cluster_and_label_topics",
                "delete_topic",
            }
        ),
        ("主题", "分类", "归类", "聚类", "标签"),
    ),
    ToolGroup(
        "write",
        "写作、工作区与文档",
        "会话工作区读写文件、编辑长文档章节、插入引用——写综述/对比表/计划时用",
        frozenset(
            {
                "workspace_list",
                "workspace_read",
                "workspace_write",
                "workspace_delete",
                "read_document",
                "update_document_section",
                "append_to_document_section",
                "add_document_citation",
            }
        ),
        (
            "综述",
            "草稿",
            "写一",
            "写作",
            "文档",
            "章节",
            "引用",
            "工作区",
            "笔记",
            "对比表",
        ),
    ),
    ToolGroup(
        "translate",
        "翻译",
        "翻译选中片段或整篇论文",
        frozenset({"translate_selection", "translate_full_paper"}),
        ("翻译", "译文", "中译", "英译"),
    ),
    ToolGroup(
        "memory",
        "长期记忆管理",
        "检索/列出/置顶/删除长期记忆（保存新记忆的 remember 已在基础工具里）",
        frozenset(
            {"recall", "list_memories", "forget_memory", "pin_memory", "update_memory"}
        ),
        ("记忆", "记得", "之前说过", "忘掉", "别记"),
    ),
    ToolGroup(
        "tasks",
        "任务与会话管理",
        "列任务、重试/取消任务、列历史会话、重命名或删除会话",
        frozenset(
            {
                "list_tasks",
                "retry_task",
                "cancel_task",
                "list_conversations",
                "get_conversation_messages",
                "rename_conversation",
                "delete_conversation",
            }
        ),
        ("任务", "队列", "重试", "取消", "会话", "对话历史", "改名"),
    ),
    ToolGroup(
        "system",
        "系统配置与诊断",
        "读/改 LLM、embedding、RAG、翻译配置；自检、看错误日志、查 Qdrant、重向量化",
        frozenset(
            {
                "read_current_config",
                "switch_llm_provider",
                "switch_embed_provider",
                "update_rag_settings",
                "update_translation_provider",
                "run_system_self_check",
                "get_recent_errors",
                "get_agent_events",
                "check_pipeline_health",
                "inspect_qdrant_collection",
                "tail_backend_logs",
                "revectorize_stale_papers",
                "cleanup_orphan_collections",
            }
        ),
        (
            "配置",
            "设置",
            "切换模型",
            "报错",
            "日志",
            "自检",
            "诊断",
            "qdrant",
            "向量化失败",
        ),
    ),
    ToolGroup(
        "advanced",
        "高级执行与技能",
        "跑 Python 代码做计算/画图、把子任务派给子 agent、查看或固化预设技能",
        frozenset(
            {"run_python", "delegate_subtask", "list_skills", "create_or_update_skill"}
        ),
        ("算一下", "画图", "统计一下", "python", "技能", "skill", "拆成子任务"),
    ),
)

_GROUP_BY_ID: dict[str, ToolGroup] = {g.group_id: g for g in TOOL_GROUPS}

_GROUP_BY_TOOL: dict[str, str] = {
    name: g.group_id for g in TOOL_GROUPS for name in g.tools
}

#: MCP server 在启动时 extend 进 TOOL_SPECS 的工具统一归到这个动态组。
MCP_GROUP_ID = "mcp"


def group_of(tool_name: str) -> str | None:
    """返回工具所属组 id；基础工具返回 None（无需加载），MCP 工具返回 'mcp'。"""
    if tool_name in BASE_TOOLS:
        return None
    if tool_name.startswith("mcp__"):
        return MCP_GROUP_ID
    return _GROUP_BY_TOOL.get(tool_name)


def known_group_ids(all_specs: Iterable[dict[str, Any]]) -> list[str]:
    """静态组 + （若当前挂了 MCP server）动态 mcp 组。"""
    ids = [g.group_id for g in TOOL_GROUPS]
    if any(str(s.get("name", "")).startswith("mcp__") for s in all_specs):
        ids.append(MCP_GROUP_ID)
    return ids


def load_toolset_spec(
    all_specs: Iterable[dict[str, Any]], active: set[str]
) -> dict[str, Any]:
    """生成 load_toolset 元工具的 schema，描述里带上「还没加载的组」清单。

    已加载的组不再列出，省 token 也避免模型重复加载。
    """
    specs = list(all_specs)
    lines: list[str] = []
    for g in TOOL_GROUPS:
        if g.group_id in active:
            continue
        lines.append(f"- {g.group_id}（{g.label}）：{g.description}")
    if MCP_GROUP_ID not in active and any(
        str(s.get("name", "")).startswith("mcp__") for s in specs
    ):
        lines.append(
            f"- {MCP_GROUP_ID}（外部 MCP 工具）：当前接入的 MCP server 暴露的工具"
        )

    available = known_group_ids(specs)
    return {
        "name": LOAD_TOOLSET_NAME,
        "description": (
            "加载一组你当前还看不到的工具。系统默认只给你高频基础工具；"
            "当任务需要下面某个领域的能力时，先调本工具把该组加载进来，"
            "下一步就能直接调用组内工具（加载后本轮一直有效）。\n"
            "可一次传多个组。可加载的组：\n"
            + ("\n".join(lines) if lines else "（全部已加载）")
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "groups": {
                    "type": "array",
                    "items": {"type": "string", "enum": available},
                    "description": "要加载的工具组 id 列表",
                }
            },
            "required": ["groups"],
        },
    }


def preload_groups(user_message: str) -> set[str]:
    """按用户消息里的关键词预激活明显相关的组，省掉一次 load_toolset 往返。"""
    text = (user_message or "").lower()
    hit: set[str] = set()
    for g in TOOL_GROUPS:
        if any(h in text for h in g.hints):
            hit.add(g.group_id)
    # 预加载过多就失去意义了：命中超过 3 组说明关键词太泛，退回让模型自己选。
    if len(hit) > 3:
        logger.info("[tool_groups] 预加载命中 %s 组，过泛，放弃预加载", len(hit))
        return set()
    return hit


def build_tools_schema(
    all_specs: Iterable[dict[str, Any]],
    active: set[str],
    *,
    progressive: bool = True,
) -> list[dict[str, Any]]:
    """把 TOOL_SPECS 包装成 OpenAI function calling 的 tools 数组。

    progressive=False 时退回旧行为（全量下发）。
    """
    specs = list(all_specs)

    def _wrap(spec: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": spec["name"],
                "description": spec.get("description", ""),
                "parameters": spec.get(
                    "parameters", {"type": "object", "properties": {}}
                ),
            },
        }

    if not progressive:
        return [_wrap(s) for s in specs]

    out: list[dict[str, Any]] = []
    for spec in specs:
        name = str(spec.get("name", ""))
        gid = group_of(name)
        if gid is None or gid in active:
            out.append(_wrap(spec))
        elif gid not in _GROUP_BY_ID and gid != MCP_GROUP_ID:
            # 未分组的新工具：宁可多发也不能让它不可达（见 verify_tool_groups 的漂移告警）
            out.append(_wrap(spec))
    out.append(_wrap(load_toolset_spec(specs, active)))
    return out


def resolve_requested_groups(
    raw: Any, all_specs: Iterable[dict[str, Any]]
) -> tuple[set[str], list[str]]:
    """解析 load_toolset 的入参，返回 (合法组, 非法组名)。容忍字符串/逗号分隔。"""
    if isinstance(raw, str):
        items = [x.strip() for x in raw.replace("，", ",").split(",")]
    elif isinstance(raw, (list, tuple)):
        items = [str(x).strip() for x in raw]
    else:
        items = []
    valid_ids = set(known_group_ids(all_specs))
    ok = {x for x in items if x in valid_ids}
    bad = [x for x in items if x and x not in valid_ids]
    return ok, bad


def verify_tool_groups(all_specs: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
    """对账：每个声明的工具都应落在 BASE_TOOLS 或某个组里，且组里不应有幽灵工具。

    启动时由 app.main 调一次打日志——新增工具忘了分组会导致它永远拿不到
    （被 build_tools_schema 的 fallback 兜住，但仍然是配置漂移，要看得见）。
    """
    declared = {
        str(t.get("name"))
        for t in all_specs
        if not str(t.get("name", "")).startswith("mcp__")
    }
    assigned = set(BASE_TOOLS) | set(_GROUP_BY_TOOL)
    return {
        "ungrouped": sorted(declared - assigned),
        "grouped_but_undeclared": sorted(assigned - declared),
    }


def group_summary_line(active: set[str]) -> str:
    """给日志/事件用的一行摘要。"""
    if not active:
        return "base"
    return "base+" + ",".join(sorted(active))
