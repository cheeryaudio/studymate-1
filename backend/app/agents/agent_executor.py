# Agent 可执行工具 facade：保留运行时契约、分派与兼容导出；具体实现按领域拆包。
from __future__ import annotations

import asyncio
from typing import Any

from app.agents.tool_handlers import (
    acquisition,
    analysis,
    content,
    graph,
    library,
    memory,
    orchestration,
    system,
    tasks_conversations,
    topics,
    translation,
)
from app.agents.tool_runtime import (  # noqa: F401
    AgentContext,
    PlanItem,
    TaskPlan,
    ToolResult,
)
from app.agents.tool_specs import TOOL_SPECS, tools_prompt_block  # noqa: F401
from app.agents.tool_support import _find_paper, _fire_and_forget  # noqa: F401
from app.utils.logger import get_logger

logger = get_logger(__name__)

# Private aliases keep existing imports working while implementations live by domain.
_BACKEND_ROOT = system._BACKEND_ROOT
_ENV_PATH = system._ENV_PATH
_MAX_DELEGATE_DEPTH = orchestration._MAX_DELEGATE_DEPTH
_MAX_PRIORITY_FOR_AGENT = orchestration._MAX_PRIORITY_FOR_AGENT
_MAX_USER_SKILLS = orchestration._MAX_USER_SKILLS
_REVIEW_CHECK_DETAILS = orchestration._REVIEW_CHECK_DETAILS
_REVIEW_SYSTEM_PROMPT = orchestration._REVIEW_SYSTEM_PROMPT
_VALID_PLAN_STATUSES = orchestration._VALID_PLAN_STATUSES
_VALID_REVIEW_CHECKS = orchestration._VALID_REVIEW_CHECKS
_apply_provider_env = system._apply_provider_env
_normalize_title_tokens = acquisition._normalize_title_tokens
_search_arxiv_for_alternative = acquisition._search_arxiv_for_alternative
_short_tool_history = orchestration._short_tool_history
_title_similarity = acquisition._title_similarity
_tool_add_document_citation = content._tool_add_document_citation
_tool_analyze = analysis._tool_analyze
_tool_append_document_section = content._tool_append_document_section
_tool_assign_paper_to_topic = topics._tool_assign_paper_to_topic
_tool_auto_classify_paper = topics._tool_auto_classify_paper
_tool_cancel_task = tasks_conversations._tool_cancel_task
_tool_check_pipeline_health = system._tool_check_pipeline_health
_tool_cleanup_orphan_collections = system._tool_cleanup_orphan_collections
_tool_cluster_and_label_topics = topics._tool_cluster_and_label_topics
_tool_confirm_downloads = acquisition._tool_confirm_downloads
_tool_create_or_update_skill = orchestration._tool_create_or_update_skill
_tool_create_topic = topics._tool_create_topic
_tool_delegate_subtask = orchestration._tool_delegate_subtask
_tool_delete_conversation = tasks_conversations._tool_delete_conversation
_tool_delete_graph_entity = graph._tool_delete_graph_entity
_tool_delete_paper = library._tool_delete_paper
_tool_delete_papers = library._tool_delete_papers
_tool_delete_topic = topics._tool_delete_topic
_tool_extract_graph = graph._tool_extract_graph
_tool_fetch_url = content._tool_fetch_url
_tool_find_alternative_source = acquisition._tool_find_alternative_source
_tool_find_papers_by_entities = library._tool_find_papers_by_entities
_tool_find_similar_papers = library._tool_find_similar_papers
_tool_force_paper_status = library._tool_force_paper_status
_tool_forget_memory = memory._tool_forget_memory
_tool_get_agent_events = system._tool_get_agent_events
_tool_get_conversation_messages = tasks_conversations._tool_get_conversation_messages
_tool_get_current_time = system._tool_get_current_time
_tool_get_graph_data = graph._tool_get_graph_data
_tool_get_paper_detail = library._tool_get_paper_detail
_tool_get_paper_tasks = acquisition._tool_get_paper_tasks
_tool_get_paper_text = library._tool_get_paper_text
_tool_get_recent_errors = system._tool_get_recent_errors
_tool_import_paper_from_url = acquisition._tool_import_paper_from_url
_tool_ingest = acquisition._tool_ingest
_tool_inspect_qdrant_collection = system._tool_inspect_qdrant_collection
_tool_library_overview = library._tool_library_overview
_tool_list_conversations = tasks_conversations._tool_list_conversations
_tool_list_memories = memory._tool_list_memories
_tool_list_papers = library._tool_list_papers
_tool_list_pending_papers = library._tool_list_pending_papers
_tool_list_skills = orchestration._tool_list_skills
_tool_list_tasks = tasks_conversations._tool_list_tasks
_tool_list_topics = topics._tool_list_topics
_tool_mcp_call = orchestration._tool_mcp_call
_tool_merge_graph_entities = graph._tool_merge_graph_entities
_tool_pin_memory = memory._tool_pin_memory
_tool_query_rag = library._tool_query_rag
_tool_queue_download = acquisition._tool_queue_download
_tool_read_current_config = system._tool_read_current_config
_tool_read_document = content._tool_read_document
_tool_recall = memory._tool_recall
_tool_remember = memory._tool_remember
_tool_rename_conversation = tasks_conversations._tool_rename_conversation
_tool_replace_paper_url_and_retry = acquisition._tool_replace_paper_url_and_retry
_tool_retry_task = tasks_conversations._tool_retry_task
_tool_revectorize_stale_papers = system._tool_revectorize_stale_papers
_tool_run_python = orchestration._tool_run_python
_tool_run_search_pipeline = acquisition._tool_run_search_pipeline
_tool_run_system_self_check = system._tool_run_system_self_check
_tool_search_external = acquisition._tool_search_external
_tool_search_local = library._tool_search_local
_tool_search_within_paper = library._tool_search_within_paper
_tool_self_review = orchestration._tool_self_review
_tool_set_rag_top_k = library._tool_set_rag_top_k
_tool_suggest_angles = analysis._tool_suggest_angles
_tool_summarize_library = library._tool_summarize_library
_tool_switch_embed_provider = system._tool_switch_embed_provider
_tool_switch_llm_provider = system._tool_switch_llm_provider
_tool_tail_backend_logs = system._tool_tail_backend_logs
_tool_translate_full_paper = translation._tool_translate_full_paper
_tool_translate_selection = translation._tool_translate_selection
_tool_update_document_section = content._tool_update_document_section
_tool_update_memory = memory._tool_update_memory
_tool_update_paper_metadata = library._tool_update_paper_metadata
_tool_update_rag_settings = system._tool_update_rag_settings
_tool_update_task_plan = orchestration._tool_update_task_plan
_tool_update_translation_provider = system._tool_update_translation_provider
_tool_wait_for_paper_pipeline = acquisition._tool_wait_for_paper_pipeline
_tool_web_search = content._tool_web_search
_tool_workspace_delete = content._tool_workspace_delete
_tool_workspace_list = content._tool_workspace_list
_tool_workspace_read = content._tool_workspace_read
_tool_workspace_write = content._tool_workspace_write


async def execute_tool(
    ctx: AgentContext,
    name: str,
    arguments: dict[str, Any],
) -> ToolResult:
    """统一兜底硬超时 180s：任何 tool 单次执行超过 3 分钟强制中止，
    避免 LLM hang / 外网 hang 让 chat_stream tool_call 永远 running。
    search_external_papers 内部还有自己的 150s 更严 timeout（嵌套生效）。"""
    try:
        return await asyncio.wait_for(
            _execute_tool_impl(ctx, name, arguments), timeout=180.0
        )
    except TimeoutError:
        logger.warning("[agent_executor] tool %s timed out >180s", name)
        return ToolResult(
            ok=False,
            summary=f"工具 {name} 执行超过 180 秒被强制中止；可重试或换换关键词",
            data={"error": "timeout", "tool": name},
        )


async def _execute_tool_impl(
    ctx: AgentContext,
    name: str,
    arguments: dict[str, Any],
) -> ToolResult:
    args = arguments or {}
    try:
        if name == "search_external_papers":
            try:
                return await asyncio.wait_for(
                    _tool_search_external(ctx, args), timeout=240.0
                )
            except TimeoutError:
                return ToolResult(
                    ok=False,
                    summary=(
                        "外网搜索超时（>240s）。可能 LLM 评分或外网检索 hang，"
                        "请缩短关键词或稍后重试。"
                    ),
                    data={"error": "timeout", "tool": "search_external_papers"},
                )
        if name.startswith("mcp__"):
            return await _tool_mcp_call(ctx, name, args)
        handler = _TOOL_HANDLERS.get(name)
        if handler is None:
            return ToolResult(False, f"未知工具：{name}", {"error": "unknown_tool"})
        if name in _NO_ARG_TOOLS:
            return await handler(ctx)  # type: ignore[call-arg]
        return await handler(ctx, args)  # type: ignore[call-arg]
    except Exception as e:
        logger.exception("[agent_executor] tool %s failed", name)
        return ToolResult(False, f"工具 {name} 执行失败：{e}", {"error": str(e)})


_NO_ARG_TOOLS: frozenset[str] = frozenset(
    {"confirm_pending_downloads", "get_library_overview"}
)

def _merge_handler_groups(*groups: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for group in groups:
        duplicates = merged.keys() & group.keys()
        if duplicates:
            names = ", ".join(sorted(duplicates))
            raise RuntimeError(f"duplicate agent tool handlers: {names}")
        merged.update(group)
    return merged


_TOOL_HANDLERS = _merge_handler_groups(
    acquisition.HANDLERS,
    analysis.HANDLERS,
    content.HANDLERS,
    graph.HANDLERS,
    library.HANDLERS,
    memory.HANDLERS,
    orchestration.HANDLERS,
    system.HANDLERS,
    tasks_conversations.HANDLERS,
    topics.HANDLERS,
    translation.HANDLERS,
)


def verify_tool_registry() -> dict[str, list[str]]:
    """对账分派表与 TOOL_SPECS，返回声明了但没实现 / 实现了但没声明的工具名。

    启动时由 app.main 调一次并打日志：以前两边不一致只有等 LLM 真去调那个工具
    才会暴露成一句「未知工具」。MCP 工具（mcp__ 前缀）走独立分派，不参与对账。
    """
    declared = {
        str(t.get("name"))
        for t in TOOL_SPECS
        if not str(t.get("name", "")).startswith("mcp__")
    }
    implemented = set(_TOOL_HANDLERS) | {"search_external_papers"}
    return {
        "declared_not_implemented": sorted(declared - implemented),
        "implemented_not_declared": sorted(implemented - declared),
    }
