# Agent 可执行工具：对话中调用以操作文献库、任务、RAG、外搜、图谱等。
from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.search_agent import SearchAgent
from app.api.papers import _run_preprocess_and_vectorize
from app.api.tasks import queue_download_task
from app.queue import (
    enqueue_download,
    enqueue_graph_batch,
    enqueue_graph_task,
    enqueue_preprocess_vectorize,
    enqueue_vectorize_task,
)
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.rag.library_helpers import (
    extract_library_search_topic,
    get_library_stats,
    load_vectorized_library_digest,
    search_papers_metadata,
)
from app.rag.paper_identity import expanded_search_limit
from app.utils.logger import get_logger
from app.utils.paper_delete import hard_delete_paper

logger = get_logger(__name__)


def _fire_and_forget(coro: Awaitable[Any], *, label: str = "background") -> asyncio.Task:
    """立即在当前 event loop 起一个任务执行 coro，不阻塞调用方。

    用来替代 FastAPI BackgroundTasks.add_task 在 SSE 流式工具里使用——
    FastAPI 的 background tasks 直到响应关闭才触发，而 SSE 流要在 agent 整个回合都不关闭。
    用 asyncio.create_task 则任务马上跟着 agent_loop 并发跑，wait_for_paper_pipeline
    才能在同一回合里看到任务完成。
    """
    task = asyncio.create_task(coro)

    def _on_done(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc:
            logger.warning("[%s] background task raised: %s", label, exc, exc_info=exc)

    task.add_done_callback(_on_done)
    return task


@dataclass
class PlanItem:
    """任务清单中的一项。Allen 通过 update_task_plan 工具操作。"""
    content: str        # 祈使式描述："调研 RAG 的 5 个变体"
    active_form: str    # 进行时描述："正在调研 RAG 的 5 个变体"（前端展示用）
    status: str         # pending | in_progress | completed


@dataclass
class TaskPlan:
    items: list[PlanItem] = field(default_factory=list)
    last_updated_step: int = 0


@dataclass
class AgentContext:
    session: AsyncSession
    conversation_id: str
    assistant_message_id: str
    user_message: str
    literature_sources: list[str]
    background_tasks: BackgroundTasks
    # delegate_subtask 递归深度。0=主 agent；1=子；2 已封顶。
    depth: int = 0
    # 本轮（单个 user 消息触发的 agent 循环）的任务清单；agent_loop 在循环开始时
    # 重置为空，update_task_plan 工具写入；_build_decision_messages 每轮注入到提示。
    task_plan: TaskPlan | None = None


@dataclass
class ToolResult:
    ok: bool
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    sse_events: list[dict[str, Any]] = field(default_factory=list)


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_library_overview",
        "description": "获取文献库统计与最近文献标题列表",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "list_papers",
        "description": "按状态或关键词列出文献（标题/摘要模糊匹配）",
        "parameters": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "可选，搜索关键词"},
                "status": {
                    "type": "string",
                    "description": "可选：downloaded|pending_review|vectorized|rejected 等",
                },
                "limit": {"type": "integer", "description": "最多返回条数，默认 15"},
            },
        },
    },
    {
        "name": "search_local_library",
        "description": "在本地文献库元数据中搜索与主题相关的文献（不走向量）",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索主题/关键词"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "query_library_rag",
        "description": (
            "对已向量化文献做语义检索，返回相关片段 + 召回质量评分（agentic RAG，由你驱动）。"
            "【检索前规划】复杂/多跳/含多个子点的问题：用 sub_queries 拆成 2-4 个聚焦子查询"
            "（如「X 的抗菌机制」「X 的最小抑菌浓度」），别把一整句长问题原样丢进 question。"
            "简单单点问题用 question 即可。"
            "【检索后自评】返回的 rag_meta.grade 表示召回质量：strong=可直接作答；"
            "partial=可补一次更聚焦检索；weak/empty=应改写 query 或换 strategy 重新调用本工具一次"
            "（同一问题重检上限 2 次），不要用低相关片段硬答。"
            "用户要求检索 N 篇/条时设 top_k=N（1-30），未指定则用设置页默认值。"
            "topic_id：可选，限定只在某个 topic 下的论文中检索（用 list_topics 拿 id）。"
            "strategy：vector（纯向量）| graph（仅图谱投票）| hybrid（默认，图谱+向量结合）"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "要问文献库的问题（单点问题用这个；拆了 sub_queries 时可省略）",
                },
                "sub_queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "可选，2-4 个聚焦子查询；用于把复杂/多跳问题拆开分别检索后合并去重。"
                        "传了它就以它为准（question 可省）"
                    ),
                },
                "top_k": {
                    "type": "integer",
                    "description": "本次召回片段上限（1-30），默认用配置 RAG_TOP_K",
                },
                "topic_id": {
                    "type": "string",
                    "description": "可选，限定主题；不传则全库检索",
                },
                "strategy": {
                    "type": "string",
                    "description": "vector | graph | hybrid（默认 hybrid）",
                },
            },
        },
    },
    {
        "name": "find_papers_by_entities",
        "description": (
            "从问题里抽实体，匹配图谱节点，按共现投票出 top-K 候选论文。"
            "用于路由（'这个问题该看哪些论文'）；不生成回答，只列论文。"
            "前提：相关论文已跑过 extract_knowledge_graph 有实体"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "top_k": {"type": "integer", "description": "默认 8，最大 30"},
            },
            "required": ["question"],
        },
    },
    {
        "name": "set_rag_top_k",
        "description": (
            "将 RAG 默认 Top-K 写入系统配置（后续未指定 top_k 的 query_library_rag 使用）。"
            "用户明确要求「找 N 篇」时，也可仅在 query_library_rag 传 top_k=N。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "top_k": {"type": "integer", "description": "1-30"},
            },
            "required": ["top_k"],
        },
    },
    {
        "name": "search_external_papers",
        "description": (
            "从 arXiv/PubMed 等外网检索新论文，生成下载候选列表（需用户界面确认后下载）。"
            "**query 写法（关键）**：PubMed 用 implicit AND，关键词越多命中越少；"
            "建议 ≤4 个英文关键词，**不要堆叠多个年份**（如 `2023 2024 2025` 会被当 date 字段 AND 进去把命中压到 0），"
            "时间窗口若需要，写**一个**年份即可（如 `2024`）或用一个连字符段（如 `2023-2025`）。"
            "若关键词较多，优先**主题词在前**（如 `antimicrobial peptide`），方法/技术词放后面。"
            "若上一次 search 命中 0，应该**精简 query** 重试，不要换更复杂的 query。"
            " "
            "**返回的 candidate batch 已做过下载性筛选**：高风险/闭源 (high+blocked) 不进 batch，只把 low+medium 进 candidates 并按 risk 排序；"
            "若第一轮可下载 < 用户要求的 max_results，会**自动加宽搜索一次**补齐。"
            "被剔的题录在 `dropped_undownloadable` 字段里，**不要再二次筛**；"
            "如果 `count < target`，可换 query 重试 / 或调 find_alternative_source 找 arXiv preprint 替代。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "英文检索关键词短语；≤4 个关键词，至多 1 个年份",
                },
                "max_results": {"type": "integer", "description": "默认 5，最大 20"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "confirm_pending_downloads",
        "description": (
            "把当前会话的候选论文批次提交进下载队列。"
            "**这是异步排队，不代表下载成功**——arXiv/PMC/Unpaywall 抓 PDF 经常失败。"
            "排完后必须用 wait_for_paper_pipeline 或 get_paper_tasks 真正确认下载结果；"
            "不要在没确认结果前告诉用户「已经下载完成」"
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "queue_paper_download",
        "description": (
            "为指定 paper_id 异步入队 PDF 下载。**只是排队**，几秒到几十秒后才有结果。"
            "可能因为 arXiv 限流 / PDF 不开放 / 网络抖动失败，error_message 会写进 AgentTask。"
            "用户问「下完了吗」时必须用 wait_for_paper_pipeline 或 get_paper_tasks 看真实状态，"
            "不要装作已下载"
        ),
        "parameters": {
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    },
    {
        "name": "get_current_time",
        "description": "返回当前 UTC 时间和易读字符串；用户问「本周/今天」之类的时间相关问题时先调它",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "read_current_config",
        "description": (
            "读取当前 LLM/Embedding/Rerank/RAG/翻译/对话 配置（API Key 已屏蔽）。"
            "用户问「现在用什么模型」「rag 设置是什么」这类配置问题时直接调它，不要凭印象答"
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "update_memory",
        "description": (
            "修改一条已存在的长期记忆（content/kind/tags/pinned/confidence 任意子集）。"
            "content 改了会重新做 embedding。比 delete + remember 更轻"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string"},
                "content": {"type": "string"},
                "kind": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "pinned": {"type": "boolean"},
                "confidence": {"type": "number"},
            },
            "required": ["memory_id"],
        },
    },
    {
        "name": "update_paper_metadata",
        "description": (
            "修正论文的标题/作者/摘要/doi/arxiv_id。"
            "用于：arXiv 抓回来的 authors 是脏 JSON 串、标题截断、用户手动修订等"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "title": {"type": "string"},
                "authors": {
                    "description": "作者列表或字符串。传 list 会原样存为 JSON 字符串",
                    "anyOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                },
                "abstract": {"type": "string"},
                "doi": {"type": "string"},
                "arxiv_id": {"type": "string"},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "merge_graph_entities",
        "description": (
            "把多个 GraphEntity 合并到 target_id。源实体的关系会迁到 target；paper_ids 取并集；"
            "源实体删除。常用于清理「DNN」与「Deep Neural Networks」这类重复"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "source_ids": {"type": "array", "items": {"type": "string"}},
                "target_id": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            "required": ["source_ids", "target_id", "confirmed"],
        },
    },
    {
        "name": "search_within_paper",
        "description": (
            "在单篇论文的向量库片段内搜索（per-paper RAG）。比 get_paper_text 拿全文给 LLM 啃要省 token。"
            "用于「这篇方法学怎么写的」「这篇的实验结果」这类窄查询"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "query": {"type": "string"},
                "top_k": {"type": "integer", "description": "默认 6，最大 20"},
            },
            "required": ["paper_id", "query"],
        },
    },
    {
        "name": "find_similar_papers",
        "description": (
            "基于该论文已有向量片段（平均向量）在 Qdrant 里找相似论文。"
            "用于「跟这篇相似的还有哪些」「下一篇该读什么」"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "top_k": {"type": "integer", "description": "默认 5，最大 20"},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "import_paper_from_url",
        "description": (
            "用户贴个 arXiv 链接/DOI/普通 URL 想入库时调用。"
            "支持 https://arxiv.org/abs/X、https://arxiv.org/pdf/X.pdf、纯 arxiv_id（如 2103.01498）、"
            "DOI（10.x/y）。识别后建 Paper 行 + 排队下载流水线。"
            "排队后用 wait_for_paper_pipeline 确认实际结果"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url_or_id": {"type": "string", "description": "完整链接、arxiv_id 或 DOI"},
            },
            "required": ["url_or_id"],
        },
    },
    {
        "name": "find_alternative_source",
        "description": (
            "已知某篇论文（通常是被出版方反爬挡住、download_risk=high 或刚失败）的 paper_id，"
            "去 arXiv 搜该论文是否有 preprint 版本。返回最佳匹配（含 arxiv_id + 相似度分数 + 标题/作者预览）。"
            "工作流：search_external_papers → 看 download_risk → 高风险/失败的篇调用本工具 → "
            "若找到 score>=0.6 的匹配，用 replace_paper_url_and_retry 把它切到 arXiv 重试"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string", "description": "库内的 paper UUID"},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "replace_paper_url_and_retry",
        "description": (
            "把库内一篇论文的下载源换成新的 arXiv（或自定义 URL），并重排下载。"
            "用法：find_alternative_source 找到匹配后，用这里切换；"
            "或用户直接给了新链接想替代。会清掉旧任务的 rejected 状态，重新走完整下载流水线。"
            "排完后必须用 wait_for_paper_pipeline 确认结果"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "new_arxiv_id": {"type": "string", "description": "arXiv id，如 2401.04088（与 new_url 二选一）"},
                "new_url": {"type": "string", "description": "完整 PDF 直链（与 new_arxiv_id 二选一）"},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "wait_for_paper_pipeline",
        "description": (
            "轮询某篇论文的后台任务直到走到稳定状态或超时，返回最终的 paper.status 与"
            "失败原因（若有）。当 agent 触发 queue_paper_download / confirm_pending_downloads / "
            "force_paper_status(preprocessing) 等异步流水线后，**必须**用这个工具确认实际结果，"
            "而不是直接告诉用户「已完成」。最长等 timeout_seconds（默认 30，最大 120）"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "timeout_seconds": {"type": "integer", "description": "最长等候秒数 1-120，默认 30"},
                "poll_interval_seconds": {
                    "type": "integer",
                    "description": "轮询间隔，默认 2，最小 1",
                },
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "analyze_paper",
        "description": "分析已下载文献的相关性并更新状态",
        "parameters": {
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    },
    {
        "name": "ingest_paper",
        "description": "将文献送入预处理+向量化流水线（入库到向量库）",
        "parameters": {
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    },
    {
        "name": "list_tasks",
        "description": "列出最近的后台任务状态",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
        },
    },
    {
        "name": "summarize_library",
        "description": "汇总已向量化文献库的标题与摘要",
        "parameters": {
            "type": "object",
            "properties": {
                "focus": {"type": "string", "description": "可选，关注方向"},
            },
        },
    },
    {
        "name": "suggest_research_angles",
        "description": "基于本地文献库给出研究切入点（先 RAG 检索）",
        "parameters": {
            "type": "object",
            "properties": {"topic": {"type": "string"}},
            "required": ["topic"],
        },
    },
    {
        "name": "extract_knowledge_graph",
        "description": "从一篇或全部已向量化文献抽取知识图谱（后台任务）",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string", "description": "单篇；与 all_vectorized 二选一"},
                "all_vectorized": {"type": "boolean", "description": "是否处理全部已向量化文献"},
            },
        },
    },
    {
        "name": "run_fulltext_search_pipeline",
        "description": "外网检索并自动跑下载+分析流水线（耗时，适合批量）",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_paper_detail",
        "description": "查询单篇文献的完整元数据（标题/作者/摘要/状态/路径/相关性评分等）",
        "parameters": {
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    },
    {
        "name": "get_paper_text",
        "description": "抽取并返回某篇 PDF 的正文文本（首次调用会做 PDF 解析并缓存）。LLM 需要真正读论文内容时使用",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "max_chars": {
                    "type": "integer",
                    "description": "正文截断长度，默认 8000，最大 30000",
                },
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "list_conversations",
        "description": "列出所有历史会话（id、标题、消息条数、更新时间）",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "最多返回数量，默认 30"}},
        },
    },
    {
        "name": "get_conversation_messages",
        "description": "获取指定会话的历史消息（按时间正序）",
        "parameters": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "string"},
                "limit": {"type": "integer", "description": "最多返回消息数，默认 50"},
            },
            "required": ["conversation_id"],
        },
    },
    {
        "name": "list_pending_papers",
        "description": "列出处于 pending_review 状态的待审核文献（按相关性降序）",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "最多条数，默认 20"}},
        },
    },
    {
        "name": "get_graph_data",
        "description": "获取知识图谱节点/边数据；可按 paper_id、最小重要度、实体类型筛选",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string", "description": "可选，只看某篇文献相关的子图"},
                "min_importance": {"type": "number", "description": "0-1，默认 0.6"},
                "entity_types": {
                    "type": "string",
                    "description": "可选，逗号分隔实体类型过滤",
                },
            },
        },
    },
    {
        "name": "get_paper_tasks",
        "description": "查看某篇文献相关的处理任务记录（下载/分析/向量化/图谱）",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "limit": {"type": "integer", "description": "默认 20"},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "translate_selection",
        "description": "翻译一段文本（划词翻译，不绑定文献）",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要翻译的源文本"},
                "target_lang": {"type": "string", "description": "目标语言代码，如 zh/en，默认 zh"},
                "source_lang": {"type": "string", "description": "源语言代码，默认 auto"},
                "mode": {"type": "string", "description": "free | ai，默认 free（用配置的免费引擎）"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "translate_full_paper",
        "description": "翻译整篇文献正文（结果会落库；同一目标语言重复调用会复用缓存除非 force=true）",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "target_lang": {"type": "string", "description": "默认 zh"},
                "source_lang": {"type": "string", "description": "默认 auto"},
                "mode": {"type": "string", "description": "free | ai，默认 free"},
                "force": {"type": "boolean", "description": "true 时重新翻译覆盖缓存"},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "retry_task",
        "description": "重试一个已失败的任务（仅 failed 状态可重试）",
        "parameters": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "cancel_task",
        "description": "删除某条任务记录。运行中任务无法真正撤回，仅清除记录，慎用",
        "parameters": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "rename_conversation",
        "description": "修改某个会话的标题",
        "parameters": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "string"},
                "title": {"type": "string"},
            },
            "required": ["conversation_id", "title"],
        },
    },
    {
        "name": "delete_conversation",
        "description": "永久删除一个会话及其所有消息。先列出后请用户明确确认再调用",
        "parameters": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "string"},
                "confirmed": {"type": "boolean", "description": "用户已明确确认"},
            },
            "required": ["conversation_id", "confirmed"],
        },
    },
    {
        "name": "delete_graph_entity",
        "description": "永久删除一个知识图谱节点及其所有边。先确认实体含义再请用户确认",
        "parameters": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "confirmed": {"type": "boolean", "description": "用户已明确确认"},
            },
            "required": ["entity_id", "confirmed"],
        },
    },
    {
        "name": "switch_llm_provider",
        "description": (
            "切换 LLM 供应商（写入 .env，自动重载+探活，失败自动回滚）。"
            "改 LLM 会影响整个对话与分析能力，必须先告知用户改成什么再请其确认。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "provider": {
                    "type": "string",
                    "description": "openai | deepseek | anthropic | gemini | ollama | azure | custom 等（详见 provider_table）",
                },
                "model": {"type": "string"},
                "api_key": {"type": "string", "description": "新 API Key；留空保留旧值"},
                "base_url": {
                    "type": "string",
                    "description": "自定义网关 / Ollama 必填",
                },
                "connection_mode": {
                    "type": "string",
                    "description": "official_api | custom_gateway，默认 official_api",
                },
                "confirmed": {"type": "boolean"},
            },
            "required": ["provider", "model", "confirmed"],
        },
    },
    {
        "name": "switch_embed_provider",
        "description": (
            "切换 Embedding 供应商（写入 .env，自动重载+探活，失败自动回滚）。"
            "改 Embedding 会影响向量化与 RAG 检索，必须先确认。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "model": {"type": "string"},
                "api_key": {"type": "string"},
                "base_url": {"type": "string"},
                "connection_mode": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            "required": ["provider", "model", "confirmed"],
        },
    },
    {
        "name": "update_rag_settings",
        "description": "调整 RAG 默认 top_k 与是否使用 rerank（写入 .env）。低风险但仍要求用户确认",
        "parameters": {
            "type": "object",
            "properties": {
                "top_k": {"type": "integer", "description": "1-30；不传则不改"},
                "use_rerank": {"type": "boolean", "description": "true/false；不传则不改"},
                "confirmed": {"type": "boolean"},
            },
            "required": ["confirmed"],
        },
    },
    {
        "name": "update_translation_provider",
        "description": "切换免费翻译引擎及 LibreTranslate / 百度 API 配置",
        "parameters": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "description": "google | bing | baidu | libretranslate"},
                "libretranslate_base_url": {"type": "string"},
                "libretranslate_api_key": {"type": "string"},
                "baidu_app_id": {"type": "string"},
                "baidu_secret_key": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            "required": ["provider", "confirmed"],
        },
    },
    {
        "name": "run_system_self_check",
        "description": "对当前 LLM / Embedding / Rerank 配置发起最小探测请求并报告延迟。只读，不需 confirmed",
        "parameters": {
            "type": "object",
            "properties": {
                "provider_type": {
                    "type": "string",
                    "description": "llm | embed | rerank | all（默认 all）",
                },
            },
        },
    },
    {
        "name": "force_paper_status",
        "description": (
            "强制改写某篇文献状态。用于修复卡在 analyzing/preprocessing 的文献，"
            "或把 rejected 重新激活回 pending_review。会触发对应后续流水线"
            "（preprocessing→预处理+向量化）。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "status": {
                    "type": "string",
                    "description": "found | downloaded | analyzing | pending_review | preprocessing | vectorized | rejected | failed",
                },
                "confirmed": {"type": "boolean", "description": "用户已明确确认"},
            },
            "required": ["paper_id", "status", "confirmed"],
        },
    },
    {
        "name": "get_recent_errors",
        "description": (
            "查询最近的失败事件：失败任务（AgentTask.status=failed） + 失败 agent 事件。"
            "用于回答「为什么这篇没向量化 / 那个任务为什么挂了」这类问题"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "window_minutes": {"type": "integer", "description": "时间窗，分钟；默认 60，最大 1440"},
                "limit": {"type": "integer", "description": "每类返回上限，默认 20，最大 100"},
            },
        },
    },
    {
        "name": "get_agent_events",
        "description": "获取 agent 工具调用事件（含 tool_call/tool_result/confirmation_required），可按会话过滤",
        "parameters": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "string", "description": "可选，仅查某会话"},
                "limit": {"type": "integer", "description": "默认 20，最大 100"},
                "status": {"type": "string", "description": "可选过滤：success | failed | pending | info"},
            },
        },
    },
    {
        "name": "check_pipeline_health",
        "description": (
            "盘点系统健康度：按状态/类型聚合任务数、列出运行超过阈值的疑似卡住任务、"
            "统计 papers 各状态分布。无参直接调用即可。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "stuck_minutes": {
                    "type": "integer",
                    "description": "判定为 stuck 的运行时长，分钟；默认 30",
                },
            },
        },
    },
    {
        "name": "inspect_qdrant_collection",
        "description": "查看 Qdrant 集合状态：点数、向量维度、索引状态等",
        "parameters": {
            "type": "object",
            "properties": {
                "collection": {
                    "type": "string",
                    "description": "集合名；不传则同时查文献片段与长期记忆两个集合",
                },
            },
        },
    },
    {
        "name": "tail_backend_logs",
        "description": (
            "读取后端日志文件最后 N 行（来自滚动文件副本，非 docker logs）。"
            "可按等级、关键词过滤。用于自检与排错"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "lines": {"type": "integer", "description": "默认 100，最大 1000"},
                "level": {
                    "type": "string",
                    "description": "可选过滤：DEBUG | INFO | WARNING | ERROR | CRITICAL",
                },
                "grep": {"type": "string", "description": "可选关键词（区分大小写）"},
            },
        },
    },
    {
        "name": "revectorize_stale_papers",
        "description": (
            "把所有用旧 embed 模型向量化的论文（embed_provider/model != 当前）"
            "重新跑预处理+向量化流水线。confirmed=false 时只返回干跑结果（不实际开跑），"
            "供你先告诉用户预计篇数。confirmed=true 才真正排队"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "最多处理多少篇，默认 20，最大 200"},
                "confirmed": {"type": "boolean"},
            },
        },
    },
    {
        "name": "cleanup_orphan_collections",
        "description": (
            "清理 Qdrant 里没人引用的旧集合：chunks 集合若没有任何 Paper 指向就算孤儿；"
            "memory 集合只保留 current，其余视为孤儿。confirmed=false 干跑列出会删什么，"
            "confirmed=true 才真删（不可恢复）"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "all | chunks | memory，默认 all",
                },
                "confirmed": {"type": "boolean"},
            },
        },
    },
    {
        "name": "list_topics",
        "description": (
            "列出文献库的所有研究主题（topic）；含每个 topic 的论文数和是否 agent 自动创建。"
            "Agent 在分类前应先看一眼现有主题列表"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "is_auto": {
                    "type": "boolean",
                    "description": "可选过滤：true 只看 agent 自动创建；false 只看用户主动建的",
                },
            },
        },
    },
    {
        "name": "create_topic",
        "description": "创建一个新的研究主题（topic）；is_auto=true 标记为待用户审核的自动建项",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "color": {"type": "string", "description": "hex 颜色（不带 #），可选"},
                "is_auto": {"type": "boolean"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "assign_paper_to_topic",
        "description": "把一篇论文归入某个 topic（多对多，可重复调用归入多个 topic）",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "topic_id": {"type": "string"},
                "relevance": {"type": "number", "description": "0-1 置信度，默认 1.0"},
            },
            "required": ["paper_id", "topic_id"],
        },
    },
    {
        "name": "auto_classify_paper",
        "description": (
            "让 LLM 给一篇论文挑最合适的现有 topic；若 allow_new=true 且无合适 topic，"
            "agent 会自动建一个新 topic（标记 is_auto=true 等用户审核）。"
            "结果直接落库（paper_topics 关联）"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string"},
                "allow_new": {"type": "boolean", "description": "默认 true"},
            },
            "required": ["paper_id"],
        },
    },
    {
        "name": "cluster_and_label_topics",
        "description": (
            "用图谱实体共现把全库论文聚类，LLM 只给每个簇起一个名（K 次 LLM 调用，K << N）。"
            "比 auto_classify_paper 逐篇调省 5-20 倍 LLM 费用。"
            "前提：论文要先跑过 extract_knowledge_graph 拿到实体。"
            "confirmed=false 时干跑（不调 LLM、不写库）；confirmed=true 才真执行"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "min_shared_entities": {
                    "type": "integer",
                    "description": "两篇论文连通的最小共享实体数，默认 2",
                },
                "min_jaccard": {
                    "type": "number",
                    "description": "可选额外条件：两篇论文实体集 Jaccard >= 此值也连通，默认 0（关闭）",
                },
                "min_cluster_size": {
                    "type": "integer",
                    "description": "小于此簇大小的不命名（默认 1，即全部命名）",
                },
                "confirmed": {"type": "boolean"},
            },
        },
    },
    {
        "name": "delete_topic",
        "description": "永久删除一个 topic 及其所有关联（论文本身不会被删，仅丢失归属）。必须 confirmed=true",
        "parameters": {
            "type": "object",
            "properties": {
                "topic_id": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            "required": ["topic_id", "confirmed"],
        },
    },
    {
        "name": "run_python",
        "description": (
            "在隔离子进程里执行一段 Python 并返回 stdout/stderr。"
            "cwd 自动切到当前会话 workspace 目录（可读写工作区文件）。"
            "有 CPU/内存/文件大小限制。**没有联网限制**：默认仍可访问外网（不要在代码里硬编码 secret）。"
            "适合：数据处理、统计、用 pandas 整理表格、解析 JSON、做计算"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python 源代码（多行）"},
                "timeout_seconds": {"type": "integer", "description": "CPU 时间上限，默认 10，最大 60"},
                "memory_mb": {"type": "integer", "description": "内存上限 MB，默认 512，最大 2048"},
            },
            "required": ["code"],
        },
    },
    {
        "name": "delegate_subtask",
        "description": (
            "把一个聚焦的子任务交给子 agent 独立处理（自己的工具循环），完成后返回总结。"
            "适合：长任务里需要并行/分支调研；或主 agent 想隔离上下文做一件专门事。"
            "子 agent 仍可用所有工具，但不能再 delegate（递归封顶 2 层）。"
            "费用：子 agent 自己也会反复调 LLM；max_steps 默认 12，按需收紧"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "给子 agent 的任务描述（请明确成果形式，如「写到 workspace/X.md」或「返回前 5 个候选」）",
                },
                "max_steps": {"type": "integer", "description": "子 agent 工具调用上限，默认 12，最大 20"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "web_search",
        "description": (
            "通用网络搜索（与 search_external_papers 不同，那是只查学术数据库）。"
            "用户问任意 niche 主题、想找博客/工具/教程/库时调此工具，再用 fetch_url 读详情。"
            "后端自动用 SearXNG（若已配置）或 DuckDuckGo"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "description": "默认 8，最大 30"},
                "backend": {
                    "type": "string",
                    "description": "auto（默认）| searxng | ddg",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_url",
        "description": (
            "通用 URL 抓取：返回任意 http(s) 页面的正文（HTML 会自动抽正文）。"
            "用户贴链接、agent 要看博客/项目主页/PDF 直链描述页时用此工具。"
            "禁止访问内网/本机地址"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "max_chars": {"type": "integer", "description": "返回正文字符上限；默认 20000"},
                "extract": {
                    "type": "string",
                    "description": "auto（默认；HTML 抽正文）| text（原文不抽）| html（保留 HTML）",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "workspace_list",
        "description": (
            "列出当前会话工作区里的文件（递归）。workspace 是 agent 跨轮持久化产出的地方"
            "（如草拟综述、对比表、临时笔记），按 conversation 隔离"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "可选，相对子目录；默认根目录"},
            },
        },
    },
    {
        "name": "workspace_read",
        "description": "读取当前会话工作区中的一个文件（UTF-8 文本；二进制只回报元信息）",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对路径"},
                "max_chars": {"type": "integer", "description": "返回字符上限，默认 50000"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "workspace_write",
        "description": (
            "向当前会话工作区写入一个文件（UTF-8 文本）。"
            "append=true 追加，不传则覆盖。写完不要在 finish 里把全文复述给用户，文件已经在那里了"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对路径（如 draft.md / notes/2026-05.md）"},
                "content": {"type": "string"},
                "append": {"type": "boolean"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "workspace_delete",
        "description": "删除工作区里的文件或子目录（不可恢复）。必须 confirmed=true",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            "required": ["path", "confirmed"],
        },
    },
    {
        "name": "remember",
        "description": (
            "把一条事实/偏好/目标/笔记写入长期记忆，跨会话保留。"
            "kind: fact(用户/环境稳定事实) | preference(用户偏好) | goal(研究方向) | note(普通笔记)。"
            "pinned=true 会让该条永远注入到 system prompt。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "记忆正文（一句话最佳）"},
                "kind": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "number", "description": "0-1，默认 0.8"},
                "pinned": {"type": "boolean", "description": "是否固定（每次必注入）"},
            },
            "required": ["content"],
        },
    },
    {
        "name": "recall",
        "description": "按语义检索长期记忆，返回 top-K 条；可按 kind 过滤",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "kind": {"type": "string"},
                "limit": {"type": "integer", "description": "默认 5，最多 20"},
                "min_score": {"type": "number", "description": "相似度阈值，默认 0.3"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "list_memories",
        "description": "枚举长期记忆条目（不做语义检索），用于盘点 / 让用户审核",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string"},
                "limit": {"type": "integer", "description": "默认 30，最多 100"},
                "pinned_only": {"type": "boolean"},
            },
        },
    },
    {
        "name": "forget_memory",
        "description": "永久删除一条长期记忆（含向量）。必须经用户确认",
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            "required": ["memory_id", "confirmed"],
        },
    },
    {
        "name": "pin_memory",
        "description": "把一条已存在的长期记忆设为固定/取消固定。固定的记忆每次注入 system prompt",
        "parameters": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string"},
                "pinned": {"type": "boolean"},
            },
            "required": ["memory_id", "pinned"],
        },
    },
    {
        "name": "delete_paper",
        "description": (
            "从文献库永久删除单篇文献（含 PDF、向量与元数据，不可恢复）。"
            "须先 list_papers/search_local_library 定位 paper_id，"
            "并向用户说明将删哪篇，用户明确同意后再传 confirmed=true。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {"type": "string", "description": "要删除的文献 ID"},
                "confirmed": {
                    "type": "boolean",
                    "description": "用户已明确确认删除时为 true",
                },
            },
            "required": ["paper_id", "confirmed"],
        },
    },
    {
        "name": "delete_papers",
        "description": (
            "批量永久删除多篇文献（不可恢复）。"
            "须先列出目标并请用户确认，再传 confirmed=true 与 paper_ids。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "paper_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "要删除的文献 ID 列表，最多 20 篇",
                },
                "confirmed": {
                    "type": "boolean",
                    "description": "用户已明确确认删除时为 true",
                },
            },
            "required": ["paper_ids", "confirmed"],
        },
    },
    {
        "name": "read_document",
        "description": (
            "读取写作区某文档的完整快照（标题 / 章节 / 已有引用列表）。"
            "用户在写作区与你对话时，先调它拿当前 doc 的真实结构，再决定改哪段。"
        ),
        "parameters": {
            "type": "object",
            "properties": {"doc_id": {"type": "string"}},
            "required": ["doc_id"],
        },
    },
    {
        "name": "update_document_section",
        "description": (
            "把写作区文档的某一章节内容完整替换为新文本（Markdown 字符串）。"
            "**会覆盖原内容**，请先用 read_document 看清楚旧版本再写；"
            "如只是追加用 append_to_document_section。"
            "正文里要保留 [N] 数字引用标号；如需要新增引用，先 add_document_citation 拿到编号。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "section_id": {"type": "string"},
                "content": {"type": "string", "description": "新的章节正文（Markdown）"},
            },
            "required": ["doc_id", "section_id", "content"],
        },
    },
    {
        "name": "append_to_document_section",
        "description": (
            "在写作区某章节末尾追加一段文本（自动加空行分隔）。"
            "适合『再写一段』『加一条小结』等增量操作，避免覆盖整段。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "section_id": {"type": "string"},
                "text": {"type": "string", "description": "要追加的内容"},
            },
            "required": ["doc_id", "section_id", "text"],
        },
    },
    {
        "name": "add_document_citation",
        "description": (
            "把库内一篇论文加为写作区文档的引用，自动分配 [N] 编号并出现在参考文献节。"
            "返回 number 字段即为该 paper 在文档中的引用编号。"
            "随后通常需要 update_document_section / append_to_document_section "
            "把 [N] 插进对应正文位置。"
            "如果该 paper 已是引用，会复用既有编号，不会重复加。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "paper_id": {"type": "string"},
            },
            "required": ["doc_id", "paper_id"],
        },
    },
    {
        "name": "update_task_plan",
        "description": (
            "复杂多步任务的 TODO 清单管理。何时使用："
            "1) 用户的请求需要 3 步及以上才能完成（如批量检索+下载+分析、写综述某一节、对比多个方法）；"
            "2) 用户列了多项需求（含「先 X 再 Y 然后 Z」「同时帮我 A 和 B」等）；"
            "3) 任务有不确定性，需要先拆解再逐步推进。"
            "调用模式：**每次提交完整 items 列表**（替换式，不是增量）。"
            "工作流："
            "  - 开始执行某项前：把它的 status 从 pending 改为 in_progress，再调本工具；"
            "  - 该项完成后：把它改为 completed，再调本工具；"
            "  - 同一时刻最多一项 in_progress。"
            "系统会在你下一次决策时把当前清单注入到提示，防止你迷失原始目标；"
            "**所有项都 completed 之前不要给用户最终答复**。"
            "简单单步任务（如「查文献库统计」）不需要建清单。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 20,
                    "items": {
                        "type": "object",
                        "properties": {
                            "content": {
                                "type": "string",
                                "description": "祈使式描述这一步要做什么（如「调研 RAG 的 5 个变体」）",
                            },
                            "active_form": {
                                "type": "string",
                                "description": "进行时描述（如「正在调研 RAG 的 5 个变体」），用户在 UI 上看到的展示文案",
                            },
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed"],
                            },
                        },
                        "required": ["content", "active_form", "status"],
                    },
                },
            },
            "required": ["items"],
        },
    },
    {
        "name": "self_review",
        "description": (
            "在给用户最终答复前自我审查。让另一个 LLM 实例从独立审查官视角检查你的草稿，"
            "返回需要修复的 issues 列表与 verdict（approve / revise / block）。"
            "**何时使用**："
            "1) 写作类输出（综述、对比表、修改文档章节）；"
            "2) 含 [N] 引用的答复；"
            "3) 长答复（≥500 字）或多步推理后的总结；"
            "4) task_plan 即将全部 completed、要给最终交付时。"
            "**不要每次 finish 都调**——简单查询答复（如「文献库 10 篇」「列最近 5 篇」）不需要。"
            "工作流：调用本工具拿到 issues → 如 verdict 是 revise/block 就先修再 finish；"
            "如 approve 直接 finish。修复后**不需要**再调本工具，避免无限循环。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "draft_reply": {
                    "type": "string",
                    "description": "你打算发给用户的最终答复草稿（完整中文，含 markdown 排版）",
                },
                "checks": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "coverage",
                            "fact_grounding",
                            "citation_validity",
                            "instruction_drift",
                            "completion",
                        ],
                    },
                    "description": (
                        "审查维度，默认 [coverage, fact_grounding]。"
                        "coverage=用户所有问题/要求是否都答到；"
                        "fact_grounding=结论是否真有工具结果支撑（防幻觉）；"
                        "citation_validity=草稿里 [N] 引用是否都真存在；"
                        "instruction_drift=是否偏离原始任务；"
                        "completion=task_plan 是否真完成（plan 还有未完成项时不该 finish）。"
                    ),
                },
            },
            "required": ["draft_reply"],
        },
    },
    {
        "name": "list_skills",
        "description": (
            "列出当前所有预设技能（builtin + 用户自建）。"
            "在你打算 create_or_update_skill 之前用它确认 skill_id 是否冲突、"
            "或参考已有 skill 的写法。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "enum": ["all", "builtin", "user"],
                    "description": "默认 all；builtin 是内置只读，user 是已自建的",
                },
            },
            "required": [],
        },
    },
    {
        "name": "create_or_update_skill",
        "description": (
            "把一段可复用的多步流程固化为预设技能（写入 storage/skills/<skill_id>/SKILL.md），"
            "用户后续输入命中 triggers/patterns 时会自动按 playbook 执行。"
            "适用场景：当你发现自己在反复执行同一组工具序列、或用户希望以后输入某类句式直接走固定流程时。"
            "重要约束："
            "1) skill_id 仅小写字母/数字/连字符；不能与任何 builtin skill_id 相同（builtin 只读）；"
            "2) playbook 中 tool 必须是已注册工具；args 可用占位符 $topic / $query / $user_message / $paper_id / $prev.<path>；"
            "3) priority 范围 0-5；不要给自建 skill 设高优先级压过 builtin；"
            "4) 创建/修改前应当先简短告知用户你要建什么 skill 并征求同意，再调本工具；"
            "5) 删除技能请让用户自己在 /skills 页面操作，本工具不支持删。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "skill_id": {
                    "type": "string",
                    "description": "2-64 字符，仅小写字母/数字/连字符；同 id 重复调用即更新",
                },
                "name": {"type": "string", "description": "面向用户的技能名称"},
                "description": {"type": "string", "description": "一句话说明做什么"},
                "triggers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "关键词列表（命中其一即可触发，2分/条）",
                },
                "patterns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "正则列表（命中其一加 3 分），写法用 Python re 语法",
                },
                "priority": {
                    "type": "integer",
                    "description": "0-5；默认 0",
                },
                "playbook": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tool": {"type": "string"},
                            "args": {"type": "object"},
                        },
                        "required": ["tool"],
                    },
                    "description": "固定工具顺序；每步 tool 必须是已注册工具",
                },
                "finish_from": {
                    "type": "string",
                    "enum": ["last_tool", "compose", "template", "llm_once"],
                    "description": "默认 llm_once（基于结果让 LLM 自由回话）",
                },
                "finish_template": {
                    "type": "string",
                    "description": "finish_from=template 时使用，可含占位符",
                },
                "body": {
                    "type": "string",
                    "description": "给 LLM 看的完整指导（说明如何选择工具、如何组织回话）",
                },
            },
            "required": ["skill_id", "name", "description"],
        },
    },
]


def tools_prompt_block() -> str:
    lines = ["可用工具（name / 说明 / 参数）："]
    for t in TOOL_SPECS:
        params = json.dumps(t.get("parameters", {}), ensure_ascii=False)
        lines.append(f"- {t['name']}: {t['description']} 参数 schema: {params}")
    return "\n".join(lines)


async def _find_paper(session: AsyncSession, paper_id: str) -> Paper | None:
    return await session.get(Paper, paper_id.strip())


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
    except asyncio.TimeoutError:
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
        if name == "get_library_overview":
            return await _tool_library_overview(ctx)
        if name == "list_papers":
            return await _tool_list_papers(ctx, args)
        if name == "search_local_library":
            return await _tool_search_local(ctx, args)
        if name == "query_library_rag":
            return await _tool_query_rag(ctx, args)
        if name == "find_papers_by_entities":
            return await _tool_find_papers_by_entities(ctx, args)
        if name == "set_rag_top_k":
            return await _tool_set_rag_top_k(ctx, args)
        if name == "search_external_papers":
            # 整体硬超时 240s：内部含 _parse_search_request + arxiv/SS/pubmed 并发拉取 +
            # _filter_papers_by_relevance LLM 评分，且 T2 改造后可能跑两轮 search（顶不到 N 会加宽兜底搜一次）。
            # 之前 150s 在 round1 大批 relevance 评分时已紧张，加 top-up 后必须延长。
            try:
                return await asyncio.wait_for(
                    _tool_search_external(ctx, args), timeout=240.0
                )
            except asyncio.TimeoutError:
                return ToolResult(
                    ok=False,
                    summary=(
                        "外网搜索超时（>240s）。可能 LLM 评分或外网检索 hang，"
                        "请缩短关键词或稍后重试。"
                    ),
                    data={"error": "timeout", "tool": "search_external_papers"},
                )
        if name == "confirm_pending_downloads":
            return await _tool_confirm_downloads(ctx)
        if name == "queue_paper_download":
            return await _tool_queue_download(ctx, args)
        if name == "wait_for_paper_pipeline":
            return await _tool_wait_for_paper_pipeline(ctx, args)
        if name == "get_current_time":
            return await _tool_get_current_time(ctx, args)
        if name == "read_current_config":
            return await _tool_read_current_config(ctx, args)
        if name == "update_memory":
            return await _tool_update_memory(ctx, args)
        if name == "update_paper_metadata":
            return await _tool_update_paper_metadata(ctx, args)
        if name == "merge_graph_entities":
            return await _tool_merge_graph_entities(ctx, args)
        if name == "search_within_paper":
            return await _tool_search_within_paper(ctx, args)
        if name == "find_similar_papers":
            return await _tool_find_similar_papers(ctx, args)
        if name == "import_paper_from_url":
            return await _tool_import_paper_from_url(ctx, args)
        if name == "find_alternative_source":
            return await _tool_find_alternative_source(ctx, args)
        if name == "replace_paper_url_and_retry":
            return await _tool_replace_paper_url_and_retry(ctx, args)
        if name == "read_document":
            return await _tool_read_document(ctx, args)
        if name == "update_document_section":
            return await _tool_update_document_section(ctx, args)
        if name == "append_to_document_section":
            return await _tool_append_document_section(ctx, args)
        if name == "add_document_citation":
            return await _tool_add_document_citation(ctx, args)
        if name == "analyze_paper":
            return await _tool_analyze(ctx, args)
        if name == "ingest_paper":
            return await _tool_ingest(ctx, args)
        if name == "list_tasks":
            return await _tool_list_tasks(ctx, args)
        if name == "summarize_library":
            return await _tool_summarize_library(ctx, args)
        if name == "suggest_research_angles":
            return await _tool_suggest_angles(ctx, args)
        if name == "extract_knowledge_graph":
            return await _tool_extract_graph(ctx, args)
        if name == "run_fulltext_search_pipeline":
            return await _tool_run_search_pipeline(ctx, args)
        if name == "get_paper_detail":
            return await _tool_get_paper_detail(ctx, args)
        if name == "get_paper_text":
            return await _tool_get_paper_text(ctx, args)
        if name == "list_conversations":
            return await _tool_list_conversations(ctx, args)
        if name == "get_conversation_messages":
            return await _tool_get_conversation_messages(ctx, args)
        if name == "list_pending_papers":
            return await _tool_list_pending_papers(ctx, args)
        if name == "get_graph_data":
            return await _tool_get_graph_data(ctx, args)
        if name == "get_paper_tasks":
            return await _tool_get_paper_tasks(ctx, args)
        if name == "translate_selection":
            return await _tool_translate_selection(ctx, args)
        if name == "translate_full_paper":
            return await _tool_translate_full_paper(ctx, args)
        if name == "retry_task":
            return await _tool_retry_task(ctx, args)
        if name == "cancel_task":
            return await _tool_cancel_task(ctx, args)
        if name == "rename_conversation":
            return await _tool_rename_conversation(ctx, args)
        if name == "delete_conversation":
            return await _tool_delete_conversation(ctx, args)
        if name == "delete_graph_entity":
            return await _tool_delete_graph_entity(ctx, args)
        if name == "force_paper_status":
            return await _tool_force_paper_status(ctx, args)
        if name == "switch_llm_provider":
            return await _tool_switch_llm_provider(ctx, args)
        if name == "switch_embed_provider":
            return await _tool_switch_embed_provider(ctx, args)
        if name == "update_rag_settings":
            return await _tool_update_rag_settings(ctx, args)
        if name == "update_translation_provider":
            return await _tool_update_translation_provider(ctx, args)
        if name == "run_system_self_check":
            return await _tool_run_system_self_check(ctx, args)
        if name == "get_recent_errors":
            return await _tool_get_recent_errors(ctx, args)
        if name == "get_agent_events":
            return await _tool_get_agent_events(ctx, args)
        if name == "check_pipeline_health":
            return await _tool_check_pipeline_health(ctx, args)
        if name == "inspect_qdrant_collection":
            return await _tool_inspect_qdrant_collection(ctx, args)
        if name == "tail_backend_logs":
            return await _tool_tail_backend_logs(ctx, args)
        if name == "list_topics":
            return await _tool_list_topics(ctx, args)
        if name == "create_topic":
            return await _tool_create_topic(ctx, args)
        if name == "assign_paper_to_topic":
            return await _tool_assign_paper_to_topic(ctx, args)
        if name == "auto_classify_paper":
            return await _tool_auto_classify_paper(ctx, args)
        if name == "cluster_and_label_topics":
            return await _tool_cluster_and_label_topics(ctx, args)
        if name == "delete_topic":
            return await _tool_delete_topic(ctx, args)
        if name == "run_python":
            return await _tool_run_python(ctx, args)
        if name == "delegate_subtask":
            return await _tool_delegate_subtask(ctx, args)
        if name == "web_search":
            return await _tool_web_search(ctx, args)
        if name == "fetch_url":
            return await _tool_fetch_url(ctx, args)
        if name == "workspace_list":
            return await _tool_workspace_list(ctx, args)
        if name == "workspace_read":
            return await _tool_workspace_read(ctx, args)
        if name == "workspace_write":
            return await _tool_workspace_write(ctx, args)
        if name == "workspace_delete":
            return await _tool_workspace_delete(ctx, args)
        if name == "revectorize_stale_papers":
            return await _tool_revectorize_stale_papers(ctx, args)
        if name == "cleanup_orphan_collections":
            return await _tool_cleanup_orphan_collections(ctx, args)
        if name == "remember":
            return await _tool_remember(ctx, args)
        if name == "recall":
            return await _tool_recall(ctx, args)
        if name == "list_memories":
            return await _tool_list_memories(ctx, args)
        if name == "forget_memory":
            return await _tool_forget_memory(ctx, args)
        if name == "pin_memory":
            return await _tool_pin_memory(ctx, args)
        if name == "delete_paper":
            return await _tool_delete_paper(ctx, args)
        if name == "delete_papers":
            return await _tool_delete_papers(ctx, args)
        if name == "update_task_plan":
            return await _tool_update_task_plan(ctx, args)
        if name == "self_review":
            return await _tool_self_review(ctx, args)
        if name.startswith("mcp__"):
            return await _tool_mcp_call(ctx, name, args)
        if name == "list_skills":
            return await _tool_list_skills(ctx, args)
        if name == "create_or_update_skill":
            return await _tool_create_or_update_skill(ctx, args)
        return ToolResult(False, f"未知工具：{name}", {"error": "unknown_tool"})
    except Exception as e:
        logger.exception("[agent_executor] tool %s failed", name)
        return ToolResult(False, f"工具 {name} 执行失败：{e}", {"error": str(e)})


async def _tool_library_overview(ctx: AgentContext) -> ToolResult:
    stats = await get_library_stats(ctx.session)
    result = await ctx.session.execute(
        select(Paper).order_by(Paper.updated_at.desc()).limit(12)
    )
    papers = list(result.scalars().all())
    titles = [
        f"- [{p.status.value}] {p.title or '无标题'} (id={p.id})"
        for p in papers
    ]
    summary = (
        f"文献库共 {stats['total']} 篇，已向量化 {stats['vectorized']} 篇，"
        f"有 PDF {stats['with_pdf']} 篇，流水线待处理 {stats['pending_pipeline']} 篇。"
    )
    return ToolResult(
        True,
        summary,
        {"stats": stats, "recent_titles": titles},
    )


async def _tool_list_papers(ctx: AgentContext, args: dict) -> ToolResult:
    limit = min(int(args.get("limit") or 15), 30)
    keyword = (args.get("keyword") or "").strip()
    status_raw = (args.get("status") or "").strip()
    if keyword:
        rows = await search_papers_metadata(ctx.session, keyword, limit=limit)
        items = [
            {
                "paper_id": r["paper_id"],
                "title": r.get("title", ""),
                "snippet": r.get("text", "")[:200],
            }
            for r in rows
        ]
        return ToolResult(
            True,
            f"关键词「{keyword}」匹配 {len(items)} 篇。",
            {"papers": items},
        )
    stmt = select(Paper).order_by(Paper.updated_at.desc()).limit(limit)
    if status_raw:
        try:
            st = PaperStatus(status_raw)
            stmt = stmt.where(Paper.status == st)
        except ValueError:
            pass
    result = await ctx.session.execute(stmt)
    papers = list(result.scalars().all())
    items = [
        {
            "paper_id": p.id,
            "title": p.title,
            "status": p.status.value,
            "arxiv_id": p.arxiv_id,
        }
        for p in papers
    ]
    return ToolResult(True, f"列出 {len(items)} 篇文献。", {"papers": items})


async def _tool_search_local(ctx: AgentContext, args: dict) -> ToolResult:
    query = (args.get("query") or ctx.user_message).strip()
    topic = extract_library_search_topic(query)
    limit = min(int(args.get("limit") or 10), 20)
    rows = await search_papers_metadata(ctx.session, topic or query, limit=limit)
    if not rows:
        return ToolResult(
            True,
            f"本地库未在标题/摘要中找到与「{topic or query}」明显匹配的文献。",
            {"papers": [], "query": topic or query},
        )
    papers = [
        {"paper_id": r["paper_id"], "title": r.get("title"), "text": r.get("text", "")[:300]}
        for r in rows
    ]
    return ToolResult(
        True,
        f"找到 {len(papers)} 篇可能相关的本地文献。",
        {"papers": papers, "query": topic or query},
    )


async def _tool_query_rag(ctx: AgentContext, args: dict) -> ToolResult:
    """Agentic RAG：agent 驱动检索（可拆 sub_queries）→ 工具回灌召回质量评分 →
    agent 自行判断 strong 直接答 / weak|empty 改写重检。检索内核只检索不生成 prose
    （agent 会基于 sources 自己合成答案），避免「工具内慢 LLM 生成 + agent 再合成」双重生成。
    """
    from app.rag.library_rag import retrieve_library_sources
    from app.rag.rag_settings import clamp_rag_top_k

    raw_top_k = args.get("top_k")
    top_k = clamp_rag_top_k(int(raw_top_k)) if raw_top_k is not None else None
    topic_id = (str(args.get("topic_id") or "").strip()) or None
    strategy = (str(args.get("strategy") or "hybrid").strip().lower()) or "hybrid"
    if strategy not in ("vector", "graph", "hybrid"):
        return ToolResult(False, f"strategy 非法：{strategy}", {"error": "bad_strategy"})

    # ---- 检索前 query planning：agent 可传 sub_queries 拆复杂/多跳问题 ----
    raw_subs = args.get("sub_queries")
    queries: list[str] = []
    if isinstance(raw_subs, list):
        for q in raw_subs:
            s = str(q or "").strip()
            if s:
                queries.append(s)
    queries = queries[:4]  # 防止 agent 一次拆爆，浪费检索
    if not queries:
        single = (args.get("question") or ctx.user_message or "").strip()
        if not single:
            return ToolResult(False, "question / sub_queries 均为空。", {"error": "empty_question"})
        queries = [single]

    # ---- 逐子查询检索（共享 ctx.session 串行）→ 合并去重 → grade 取最好一档 ----
    GRADE_RANK = {"empty": 0, "weak": 1, "partial": 2, "strong": 3}
    merged: list[dict] = []
    seen: set[tuple[str, str]] = set()
    per_query_meta: list[dict] = []
    best_grade = "empty"
    last_meta: dict = {}
    for q in queries:
        sources, rag_meta = await retrieve_library_sources(
            ctx.session, q, top_k=top_k, topic_id=topic_id, strategy=strategy
        )
        last_meta = rag_meta
        g = str(rag_meta.get("grade") or "empty")
        if GRADE_RANK.get(g, 0) > GRADE_RANK.get(best_grade, 0):
            best_grade = g
        per_query_meta.append(
            {
                "query": q,
                "grade": g,
                "hits": rag_meta.get("hits", 0),
                "score_stats": rag_meta.get("score_stats"),
            }
        )
        for s in sources:
            key = (str(s.get("paper_id") or ""), str(s.get("text") or "")[:80])
            if key in seen:
                continue
            seen.add(key)
            merged.append(s)

    # 汇总 rag_meta：以最后一条为底，覆盖聚合后的 hits/grade + 子查询明细
    agg_meta = dict(last_meta)
    agg_meta["hits"] = len(merged)
    agg_meta["grade"] = best_grade
    if len(queries) > 1:
        agg_meta["sub_queries"] = per_query_meta

    sse: list[dict] = [{"type": "rag_meta", "content": agg_meta}]
    if merged:
        sse.append({"type": "sources", "content": merged})

    # ---- observation：召回片段 + 质量评分 + 自评指引（弱则提示改写重检）----
    stats = agg_meta.get("score_stats") or {}
    grade_zh = {
        "strong": "充分",
        "partial": "中等",
        "weak": "偏弱",
        "empty": "未命中",
    }.get(best_grade, best_grade)
    if merged:
        # _trim_tool_obs_data 会把每条 source 截到 ~200 字并整体硬截到 4000，足够引用
        ctx_lines = []
        for i, s in enumerate(merged):
            title = str(s.get("title") or "").strip()
            text = str(s.get("text") or "").strip()
            head = f"[{i + 1}]" + (f" 《{title}》" if title else "")
            ctx_lines.append(f"{head} {text}")
        if best_grade in ("weak", "empty"):
            guidance = (
                "\n\n⚠ 召回质量偏弱：这些片段可能不足以可靠作答。请换更具体或不同表述的 query"
                "（必要时把 strategy 从 hybrid 换成 vector，或拆成 sub_queries）重新调用一次"
                " query_library_rag；同一问题重检至多 2 次。重检仍无改善再如实告知用户库内相关"
                "资料有限——不要用低相关片段硬凑答案。"
            )
        elif best_grade == "partial":
            guidance = (
                "\n\n召回质量中等：若现有片段已足以回答即可作答；若关键点缺失，"
                "可补一次更聚焦的检索。"
            )
        else:
            guidance = ""
        top = stats.get("top_score")
        summary = (
            f"已检索到 {len(merged)} 个相关片段（召回质量：{grade_zh}"
            + (f"，最高相关分 {top}" if top is not None else "")
            + "）。请据此作答并标注对应文献。\n\n"
            + "\n\n".join(ctx_lines)
            + guidance
        )
    else:
        summary = (
            "本地文献库未检索到与该问题相关的片段（召回质量：未命中）。请换不同表述或换"
            " strategy 重检一次；若仍为空，如实告知用户库内暂无相关文献，不要编造，"
            "也不要说去查 PubMed/Google Scholar。"
        )
    return ToolResult(
        True,
        summary,
        {"sources": merged, "rag_meta": agg_meta},
        sse_events=sse,
    )


async def _tool_set_rag_top_k(ctx: AgentContext, args: dict) -> ToolResult:
    from pathlib import Path

    from app.config import reload_settings
    from app.providers.registry import clear_provider_caches
    from app.rag.rag_settings import clamp_rag_top_k
    from app.utils.env_file import merge_env_updates

    try:
        top_k = clamp_rag_top_k(int(args.get("top_k")))
    except (TypeError, ValueError):
        return ToolResult(False, "top_k 须为 1-30 的整数。", {"error": "invalid_top_k"})
    env_path = Path(__file__).resolve().parent.parent.parent / ".env"
    try:
        merge_env_updates(env_path, {"RAG_TOP_K": str(top_k)})
        reload_settings()
        clear_provider_caches()
    except OSError as e:
        return ToolResult(False, f"写入配置失败：{e}", {"error": str(e)})
    return ToolResult(
        True,
        f"已将 RAG 默认 Top-K 设为 {top_k}。后续 query_library_rag 未传 top_k 时将使用该值。",
        {"top_k": top_k},
    )


async def _tool_search_external(ctx: AgentContext, args: dict) -> ToolResult:
    import asyncio as _asyncio

    from app.api.chat import (
        _batch_out,
        _create_candidate_batch,
        _filter_papers_by_relevance,
        _parse_search_request,
    )
    from app.agents.memory_store import get_research_focus
    from app.agents.download_agent import assess_download_risk, check_oa_status
    from app.config import get_settings as _gs
    from app.rag.paper_identity import identity_keys

    # 长期研究方向：进 query 构造 + relevance 过滤两道闸门
    research_focus = ""
    try:
        research_focus = await get_research_focus(ctx.session)
    except Exception as e:
        logger.warning("read research focus failed: %s", e)

    query = (args.get("query") or "").strip()
    if query:
        parsed_query = query
        parsed_max = max(1, min(20, int(args.get("max_results") or 5)))
    else:
        parsed_query, parsed_max = await _parse_search_request(
            ctx.user_message, ctx.literature_sources, research_focus=research_focus
        )

    settings = _gs()
    search_agent = SearchAgent(ctx.session)
    oa_sem = _asyncio.Semaphore(8)

    async def _annotate_oa(meta: dict) -> dict[str, Any]:
        # OpenAlex 在搜索阶段已带回确定的 OA 信号（open + 直链，或 closed）——
        # 直接复用，省去一次 Unpaywall 往返；仅当缺失/unknown 时才回查 Unpaywall。
        pre_status = meta.get("oa_status")
        if pre_status in ("open", "closed") and (pre_status == "closed" or meta.get("oa_url")):
            info = {
                "oa_status": pre_status,
                "oa_url": meta.get("oa_url"),
                "host_type": meta.get("oa_host_type"),
                "license": None,
            }
        else:
            async with oa_sem:
                info = await check_oa_status(
                    doi=meta.get("doi"),
                    arxiv_id=meta.get("arxiv_id"),
                    timeout=8.0,
                )
        risk = assess_download_risk(
            oa_status=info["oa_status"],
            arxiv_id=meta.get("arxiv_id"),
            oa_url=info["oa_url"],
            paper_url=meta.get("url"),
            host_type=info["host_type"],
        )
        meta["oa_status"] = info["oa_status"]
        meta["oa_url"] = info["oa_url"]
        meta["oa_host_type"] = info["host_type"]
        meta["download_risk"] = risk
        return {
            "title": (meta.get("title") or "")[:80],
            "doi": meta.get("doi"),
            "arxiv_id": meta.get("arxiv_id"),
            "oa_status": info["oa_status"],
            "host_type": info["host_type"],
            "download_risk": risk,
        }

    async def _run_round(round_query: str, raw_limit: int) -> tuple[list[dict], list[dict], list[dict]]:
        """跑一轮：search → relevance gate → OA pre-check。返回 (papers_with_oa, oa_summaries, relevance_rejected)。"""
        task = await search_agent.create_task(
            "search",
            {
                "query": round_query,
                "sources": ctx.literature_sources,
                "max_results": raw_limit,
                "confirm_before_download": True,
            },
            None,
        )
        out = await search_agent.execute(task)
        round_papers = list(out.get("papers") or [])

        rejected_local: list[dict] = []
        if settings.CHAT_SEARCH_RELEVANCE_GATE and round_papers:
            kept, rejected = await _filter_papers_by_relevance(
                ctx.user_message or round_query,
                round_papers,
                settings.CHAT_SEARCH_RELEVANCE_THRESHOLD,
                research_focus=research_focus,
            )
            if rejected:
                logger.info(
                    "[search_external] relevance gate: kept %d/%d, dropped %s",
                    len(kept), len(round_papers),
                    [(r["title"][:60], r["score"]) for r in rejected],
                )
                rejected_local = rejected
            round_papers = kept

        oa_summaries_local: list[dict] = []
        if round_papers:
            try:
                oa_summaries_local = await _asyncio.gather(*[_annotate_oa(p) for p in round_papers])
            except Exception as e:
                logger.warning("OA pre-check failed (non-fatal): %s", e)
        return round_papers, oa_summaries_local, rejected_local

    # ===== Round 1 =====
    r1_papers, oa_summaries, rejected_summaries = await _run_round(
        parsed_query, expanded_search_limit(parsed_max)
    )

    # T2: downloadability gate —— 进 batch 前按 download_risk 硬筛 + 排序。
    # high/blocked 进 dropped_undownloadable，不进 candidate batch，但保留题录给 agent，
    # 这样 agent 可以告诉用户「另外 X 篇是反爬/闭源，建议用 find_alternative_source 找 arXiv 替代」。
    # identity_keys 做轮间去重，避免 round-2 的同一篇重复入选。
    seen_keys: set[str] = set()

    def _take(meta: dict) -> bool:
        keys = identity_keys(meta) or {f"id:{id(meta)}"}
        if keys & seen_keys:
            return False
        seen_keys.update(keys)
        return True

    downloadable: list[dict] = []
    undownloadable: list[dict] = []
    for p in r1_papers:
        if not _take(p):
            continue
        risk = p.get("download_risk")
        (downloadable if risk in ("low", "medium") else undownloadable).append(p)

    # B: 顶不到 parsed_max 时再跑一轮加宽搜索补齐。
    # 关键约束：topup_limit 必须 **严格大于** r1_raw_limit，否则同一 query 重跑
    # 拿回的是同一批论文，dedup 后零新增——空跑一轮 LLM 评分。
    # 大小按 round1 已有 + 缺口估算，避免一次评 60 篇。
    topped_up = False
    r1_raw_limit = expanded_search_limit(parsed_max)
    deficit = parsed_max - len(downloadable)
    if deficit > 0:
        topup_limit = min(50, r1_raw_limit + max(deficit * 4, 10))
        if topup_limit > r1_raw_limit:
            logger.info(
                "[search_external] top-up: round1 gave %d downloadable, target %d (deficit %d) → search %d more",
                len(downloadable), parsed_max, deficit, topup_limit,
            )
            r2_papers, oa2, rej2 = await _run_round(parsed_query, topup_limit)
            oa_summaries = oa_summaries + oa2
            rejected_summaries = rejected_summaries + rej2
            for p in r2_papers:
                if not _take(p):
                    continue
                risk = p.get("download_risk")
                (downloadable if risk in ("low", "medium") else undownloadable).append(p)
            topped_up = True

    # 排序：low 优先于 medium（保持相关度顺序内的相对位置）
    downloadable.sort(key=lambda p: 0 if p.get("download_risk") == "low" else 1)
    selected = downloadable[:parsed_max]
    overflow_downloadable = len(downloadable) - len(selected)

    dropped_undownloadable = [
        {
            "title": (p.get("title") or "")[:80],
            "doi": p.get("doi"),
            "arxiv_id": p.get("arxiv_id"),
            "download_risk": p.get("download_risk"),
            "oa_status": p.get("oa_status"),
        }
        for p in undownloadable
    ]

    # 统计按整体（含 dropped）算，让 agent 看到全貌
    oa_open_count = sum(1 for s in oa_summaries if s.get("oa_status") == "open")
    oa_closed_count = sum(1 for s in oa_summaries if s.get("oa_status") == "closed")
    oa_unknown_count = sum(1 for s in oa_summaries if s.get("oa_status") == "unknown")
    risk_low = sum(1 for s in oa_summaries if s.get("download_risk") == "low")
    risk_medium = sum(1 for s in oa_summaries if s.get("download_risk") == "medium")
    risk_high = sum(1 for s in oa_summaries if s.get("download_risk") == "high")
    risk_blocked = sum(1 for s in oa_summaries if s.get("download_risk") == "blocked")

    batch = await _create_candidate_batch(
        ctx.session,
        ctx.conversation_id,
        ctx.assistant_message_id,
        parsed_query,
        selected,
        limit=parsed_max,
    )

    batch_out = await _batch_out(ctx.session, batch)
    n = len(batch_out.candidates)
    sse = [
        {
            "type": "paper_candidates",
            "content": batch_out.model_dump(mode="json"),
        }
    ]
    parts = []
    if n:
        pool_total = len(downloadable) + len(undownloadable)
        parts.append(
            f"外网检索完成，已为你筛出 {n} 篇大概率能下载的候选"
            f"（目标 {parsed_max} 篇，可下载池 {len(downloadable)}/{pool_total}）。"
        )
        if topped_up:
            parts.append("（第一轮不够，触发了一次加宽兜底搜索）")
        if len(undownloadable) > 0:
            parts.append(
                f"⚠ 另有 {len(undownloadable)} 篇被「不可下载闸」剔除（出版方反爬 / 闭源）——已**不进**候选列表，"
                "题录在 dropped_undownloadable 字段。需要的话用 find_alternative_source 找 arXiv preprint 替代。"
            )
        if n < parsed_max:
            parts.append(
                f"⚠ 实际只凑出 {n} 篇可下载候选（用户期望 {parsed_max}）。"
                "可以换 query 重试，或主动告知用户允许 high-risk 出版方候选（目前默认严筛）。"
            )
        parts.append("准备好后用 confirm_pending_downloads 排队，并务必跟进 wait_for_paper_pipeline。")
    else:
        if undownloadable:
            parts.append(
                f"外网检索完成：搜到 {len(undownloadable)} 篇相关论文但全部被「不可下载闸」剔除（出版方反爬 / 闭源）。"
                "建议换关键词或用 find_alternative_source 找 arXiv preprint 版本。"
            )
        else:
            parts.append("外网检索完成，但搜到的结果与库内重复或全部被相关性过滤剔除，未生成新的下载候选。")
    if rejected_summaries:
        parts.append(
            f"（已剔除 {len(rejected_summaries)} 篇与研究方向不符的结果，最低分例："
            + ", ".join(f"{r['title'][:30]}({r['score']:.1f})" for r in rejected_summaries[:3])
            + "）"
        )
    summary = " ".join(parts)
    return ToolResult(
        True,
        summary,
        {
            "batch_id": batch.id,
            "count": n,
            "target": parsed_max,
            "query": parsed_query,
            "rejected": rejected_summaries,
            "research_focus_used": bool(research_focus.strip()),
            "topped_up": topped_up,
            # T1: 给 agent 看 per-paper OA 状态，决定要不要劝退 / 找替代
            "oa_summary": {
                "open": oa_open_count,
                "closed": oa_closed_count,
                "unknown": oa_unknown_count,
            },
            "risk_summary": {
                "low": risk_low,
                "medium": risk_medium,
                "high": risk_high,
                "blocked": risk_blocked,
            },
            "papers_oa": oa_summaries,
            # T2: 被「不可下载闸」剔除的论文，不进 batch 但留题录给 agent
            "dropped_undownloadable": dropped_undownloadable,
            # 通过下载性但超出 N 的，给 agent 知道还有备选
            "overflow_downloadable": overflow_downloadable,
        },
        sse_events=sse,
    )


async def _tool_confirm_downloads(ctx: AgentContext) -> ToolResult:
    from app.api.chat import _latest_pending_batch, _queue_candidate_downloads

    batch = await _latest_pending_batch(ctx.session, ctx.conversation_id)
    if batch is None:
        return ToolResult(False, "当前会话没有待确认的下载候选批次。", {})
    n = await _queue_candidate_downloads(ctx.session, batch, ctx.background_tasks)
    return ToolResult(True, f"已为 {n} 篇候选创建下载任务，可在任务动态查看进度。", {"queued": n})


async def _tool_queue_download(ctx: AgentContext, args: dict) -> ToolResult:
    paper = await _find_paper(ctx.session, str(args.get("paper_id", "")))
    if paper is None:
        return ToolResult(False, "文献不存在。", {})
    task_id = await queue_download_task(ctx.session, paper)
    await ctx.session.commit()
    await enqueue_download(task_id)
    return ToolResult(
        True,
        f"已创建下载任务 task_id={task_id}，文献《{paper.title or paper.id}》。",
        {"task_id": task_id, "paper_id": paper.id},
    )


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


async def _tool_ingest(ctx: AgentContext, args: dict) -> ToolResult:
    paper = await _find_paper(ctx.session, str(args.get("paper_id", "")))
    if paper is None:
        return ToolResult(False, "文献不存在。", {})
    if not (paper.local_path or "").strip():
        return ToolResult(False, "文献尚无 PDF，请先下载。", {})
    paper.status = PaperStatus.preprocessing
    paper.updated_at = datetime.now(timezone.utc)
    await ctx.session.commit()
    await enqueue_preprocess_vectorize(paper.id)
    return ToolResult(
        True,
        f"已开始预处理+向量化：《{paper.title or paper.id}》，完成后状态为 vectorized。",
        {"paper_id": paper.id},
    )


async def _tool_list_tasks(ctx: AgentContext, args: dict) -> ToolResult:
    limit = min(int(args.get("limit") or 10), 30)
    result = await ctx.session.execute(
        select(AgentTask).order_by(AgentTask.created_at.desc()).limit(limit)
    )
    tasks = list(result.scalars().all())
    lines = [
        f"- {t.task_type.value} {t.status.value} paper={t.related_paper_id or '-'} id={t.id}"
        for t in tasks
    ]
    return ToolResult(True, f"最近 {len(lines)} 条任务。", {"tasks": lines})


async def _tool_summarize_library(ctx: AgentContext, args: dict) -> ToolResult:
    digest = await load_vectorized_library_digest(ctx.session)
    if not digest:
        stats = await get_library_stats(ctx.session)
        return ToolResult(
            True,
            f"尚无已向量化文献（库内共 {stats.get('total', 0)} 篇）。",
            {"digest": ""},
        )
    focus = (args.get("focus") or "").strip()
    head = f"关注方向：{focus}\n\n" if focus else ""
    return ToolResult(True, "已加载文献库摘要。", {"digest": head + digest[:8000]})


async def _tool_suggest_angles(ctx: AgentContext, args: dict) -> ToolResult:
    topic = (args.get("topic") or ctx.user_message).strip()
    rag = await _tool_query_rag(ctx, {"question": f"基于文献库，与「{topic}」相关的已有研究有哪些？"})
    return ToolResult(
        True,
        f"已检索文献库上下文。\n{rag.summary[:1500]}",
        {"rag": rag.data},
        sse_events=rag.sse_events,
    )


async def _tool_extract_graph(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.graph import _run_graph_batch, _run_graph_task

    if args.get("all_vectorized"):
        result = await ctx.session.execute(
            select(Paper.id).where(Paper.status == PaperStatus.vectorized)
        )
        paper_ids = [row[0] for row in result.all()]
        if not paper_ids:
            return ToolResult(False, "没有已向量化文献。", {})
        task_ids = []
        for pid in paper_ids:
            tid = str(uuid.uuid4())
            task_ids.append(tid)
            ctx.session.add(
                AgentTask(
                    id=tid,
                    task_type=TaskType.graph,
                    status=TaskStatus.pending,
                    input_data={"paper_id": pid},
                    related_paper_id=pid,
                )
            )
        await ctx.session.commit()
        await enqueue_graph_batch(task_ids, paper_ids, 2)
        return ToolResult(True, f"已为 {len(paper_ids)} 篇文献排队图谱抽取。", {"count": len(paper_ids)})

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "请提供 paper_id 或 all_vectorized=true。", {})
    task_id = str(uuid.uuid4())
    ctx.session.add(
        AgentTask(
            id=task_id,
            task_type=TaskType.graph,
            status=TaskStatus.pending,
            input_data={"paper_id": pid},
            related_paper_id=pid,
        )
    )
    await ctx.session.commit()
    await enqueue_graph_task(task_id, pid)
    return ToolResult(True, f"已排队图谱抽取任务 {task_id}。", {"task_id": task_id})


async def _tool_run_search_pipeline(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.tasks import _background_search

    query = (args.get("query") or "").strip()
    max_results = max(1, min(20, int(args.get("max_results") or 5)))
    if not query:
        return ToolResult(False, "需要 query 参数。", {})
    task_id = str(uuid.uuid4())
    ctx.session.add(
        AgentTask(
            id=task_id,
            task_type=TaskType.search,
            status=TaskStatus.pending,
            input_data={
                "query": query,
                "sources": ctx.literature_sources,
                "max_results": max_results,
            },
        )
    )
    await ctx.session.commit()
    _fire_and_forget(_background_search(task_id), label="_background_search")
    return ToolResult(
        True,
        f"已启动外网检索+下载分析流水线 task_id={task_id}，query={query}。",
        {"task_id": task_id},
    )


async def _tool_delete_paper(ctx: AgentContext, args: dict) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除不可恢复。请先列出目标文献并请用户明确回复「确认删除」，再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    paper_id = str(args.get("paper_id") or "").strip()
    if not paper_id:
        return ToolResult(False, "请提供 paper_id。", {"error": "missing_paper_id"})
    out = await hard_delete_paper(ctx.session, paper_id)
    if not out.get("ok"):
        return ToolResult(False, f"文献不存在：{paper_id}", {"paper_id": paper_id})
    title = out.get("title") or paper_id
    return ToolResult(
        True,
        f"已永久删除《{title}》（id={paper_id}）。",
        {"deleted": [{"paper_id": paper_id, "title": title}]},
    )


async def _tool_delete_papers(ctx: AgentContext, args: dict) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "批量删除不可恢复。请先列出目标并请用户明确确认，再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    raw_ids = args.get("paper_ids") or []
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    paper_ids = [str(p).strip() for p in raw_ids if str(p).strip()][:20]
    if not paper_ids:
        return ToolResult(False, "请提供 paper_ids 列表。", {"error": "missing_paper_ids"})

    deleted: list[dict[str, str]] = []
    not_found: list[str] = []
    for pid in paper_ids:
        out = await hard_delete_paper(ctx.session, pid)
        if out.get("ok"):
            deleted.append({"paper_id": pid, "title": str(out.get("title") or pid)})
        else:
            not_found.append(pid)

    if not deleted:
        return ToolResult(
            False,
            f"未删除任何文献（{len(not_found)} 篇不存在或已删除）。",
            {"deleted": [], "not_found": not_found},
        )
    summary = f"已永久删除 {len(deleted)} 篇文献。"
    if not_found:
        summary += f" {len(not_found)} 篇未找到：{', '.join(not_found[:5])}"
    return ToolResult(
        True,
        summary,
        {"deleted": deleted, "not_found": not_found},
    )


# ---------- Phase A: read-only tools ----------

async def _tool_get_paper_detail(ctx: AgentContext, args: dict) -> ToolResult:
    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})
    data = {
        "paper_id": paper.id,
        "title": paper.title,
        "authors": paper.authors,
        "abstract": (paper.abstract or "")[:2000],
        "status": paper.status.value,
        "source": paper.source.value if paper.source else None,
        "arxiv_id": paper.arxiv_id,
        "doi": paper.doi,
        "url": paper.url,
        "local_path": paper.local_path,
        "relevance_score": paper.relevance_score,
        "created_at": paper.created_at.isoformat() if paper.created_at else None,
        "updated_at": paper.updated_at.isoformat() if paper.updated_at else None,
    }
    return ToolResult(True, f"《{paper.title}》状态={paper.status.value}。", data)


async def _tool_get_paper_text(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.papers import _ensure_paper_text

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})

    max_chars = max(200, min(int(args.get("max_chars") or 8000), 30000))
    try:
        extracted = _ensure_paper_text(paper)
    except Exception as e:
        # _ensure_paper_text raises HTTPException; surface its detail
        detail = getattr(e, "detail", None) or str(e)
        return ToolResult(False, f"无法抽取正文：{detail}", {"paper_id": pid, "error": str(detail)})
    text = (extracted.content or "").strip()
    truncated = len(text) > max_chars
    body = text[:max_chars]
    summary = f"《{paper.title}》正文 {len(text)} 字符"
    if truncated:
        summary += f"（已截断到前 {max_chars}）"
    return ToolResult(
        True,
        summary,
        {
            "paper_id": pid,
            "title": paper.title,
            "text": body,
            "total_chars": len(text),
            "truncated": truncated,
        },
    )


async def _tool_list_conversations(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import func as _func
    from app.models.conversation import Conversation, Message

    limit = max(1, min(int(args.get("limit") or 30), 100))
    msg_count_sq = (
        select(
            Message.conversation_id.label("conv_id"),
            _func.count(Message.id).label("mc"),
        )
        .group_by(Message.conversation_id)
        .subquery()
    )
    stmt = (
        select(Conversation, _func.coalesce(msg_count_sq.c.mc, 0).label("mc"))
        .outerjoin(msg_count_sq, Conversation.id == msg_count_sq.c.conv_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    items: list[dict[str, Any]] = []
    for conv, mc in rs.all():
        items.append(
            {
                "conversation_id": conv.id,
                "title": conv.title,
                "message_count": int(mc or 0),
                "updated_at": conv.updated_at.isoformat() if conv.updated_at else None,
            }
        )
    return ToolResult(True, f"共 {len(items)} 个会话。", {"conversations": items})


async def _tool_get_conversation_messages(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.conversation import Conversation, Message

    conv_id = str(args.get("conversation_id") or "").strip()
    if not conv_id:
        return ToolResult(False, "缺少 conversation_id。", {"error": "missing_conversation_id"})
    conv = await ctx.session.get(Conversation, conv_id)
    if conv is None:
        return ToolResult(False, f"会话不存在：{conv_id}", {"conversation_id": conv_id})

    limit = max(1, min(int(args.get("limit") or 50), 200))
    stmt = (
        select(Message)
        .where(Message.conversation_id == conv_id)
        .order_by(Message.created_at.asc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    rows = list(rs.scalars().all())
    items = [
        {
            "role": m.role,
            "content": (m.content or "")[:2000],
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]
    return ToolResult(
        True,
        f"会话「{conv.title}」共 {len(items)} 条消息（最多 {limit}）。",
        {"conversation_id": conv_id, "title": conv.title, "messages": items},
    )


async def _tool_list_pending_papers(ctx: AgentContext, args: dict) -> ToolResult:
    limit = max(1, min(int(args.get("limit") or 20), 50))
    stmt = (
        select(Paper)
        .where(Paper.status == PaperStatus.pending_review)
        .order_by(Paper.relevance_score.desc().nullslast(), Paper.updated_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    rows = list(rs.scalars().all())
    items = [
        {
            "paper_id": p.id,
            "title": p.title,
            "relevance_score": p.relevance_score,
            "arxiv_id": p.arxiv_id,
        }
        for p in rows
    ]
    return ToolResult(True, f"待审核 {len(items)} 篇。", {"papers": items})


async def _tool_get_graph_data(ctx: AgentContext, args: dict) -> ToolResult:
    import json as _json
    from app.models.graph import GraphEntity, GraphRelation

    paper_id = (args.get("paper_id") or "").strip() or None
    try:
        min_importance = float(args.get("min_importance", 0.6))
    except (TypeError, ValueError):
        min_importance = 0.6
    min_importance = max(0.0, min(1.0, min_importance))
    types_raw = (args.get("entity_types") or "").strip()
    types_set = {x.strip() for x in types_raw.split(",") if x.strip()} if types_raw else None

    stmt_e = select(GraphEntity).where(GraphEntity.importance_score >= min_importance)
    if types_set:
        stmt_e = stmt_e.where(GraphEntity.type.in_(types_set))
    rs = await ctx.session.execute(stmt_e)
    entities = list(rs.scalars().all())

    def _papers_of(raw: Any) -> list[str]:
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(x) for x in raw]
        try:
            parsed = _json.loads(str(raw))
            return [str(x) for x in parsed] if isinstance(parsed, list) else []
        except Exception:
            return []

    nodes: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    for e in entities:
        if paper_id and paper_id not in _papers_of(e.paper_ids):
            continue
        nodes.append(
            {
                "id": e.id,
                "name": e.name,
                "type": e.type,
                "importance_score": e.importance_score,
            }
        )
        node_ids.add(e.id)

    rs_r = await ctx.session.execute(select(GraphRelation))
    relations = list(rs_r.scalars().all())
    links: list[dict[str, Any]] = []
    for rel in relations:
        if rel.source_id not in node_ids or rel.target_id not in node_ids:
            continue
        if paper_id and paper_id not in _papers_of(rel.paper_ids):
            continue
        links.append(
            {
                "source": rel.source_id,
                "target": rel.target_id,
                "relation": rel.relation_type,
            }
        )

    summary = f"图谱：{len(nodes)} 节点 / {len(links)} 边"
    if paper_id:
        summary += f"（focus={paper_id}）"
    return ToolResult(
        True,
        summary,
        {
            "nodes": nodes[:200],
            "links": links[:400],
            "stats": {"nodes": len(nodes), "links": len(links)},
        },
    )


async def _tool_get_paper_tasks(ctx: AgentContext, args: dict) -> ToolResult:
    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    limit = max(1, min(int(args.get("limit") or 20), 50))
    stmt = (
        select(AgentTask)
        .where(AgentTask.related_paper_id == pid)
        .order_by(AgentTask.created_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    tasks = list(rs.scalars().all())
    items = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "status": t.status.value,
            "error_message": t.error_message,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        }
        for t in tasks
    ]
    return ToolResult(
        True,
        f"paper_id={pid} 关联 {len(items)} 条任务（最近 {limit}）。",
        {"paper_id": pid, "tasks": items},
    )


# ---------- Phase B: action tools ----------

async def _tool_translate_selection(ctx: AgentContext, args: dict) -> ToolResult:
    from app.providers.base import ProviderError
    from app.providers.translation import translate_text
    from app.utils.pdf_text import strip_urls_emails

    raw = str(args.get("text") or "")
    src = strip_urls_emails(raw).strip()
    if not src:
        return ToolResult(False, "翻译文本为空。", {"error": "empty_text"})
    target = (args.get("target_lang") or "zh").strip() or "zh"
    source = (args.get("source_lang") or "auto").strip() or "auto"
    mode = (args.get("mode") or "free").strip() or "free"
    try:
        translated = await translate_text(
            src, mode=mode, source_lang=source, target_lang=target
        )
    except ProviderError as e:
        return ToolResult(False, f"翻译失败（provider）：{e}", {"error": str(e)})
    except Exception as e:
        return ToolResult(False, f"翻译失败：{e}", {"error": str(e)})
    return ToolResult(
        True,
        f"已译({source}→{target}, mode={mode}, {len(translated)}字符)。",
        {
            "source_text": src,
            "translated_text": translated,
            "source_lang": source,
            "target_lang": target,
            "mode": mode,
        },
    )


async def _tool_translate_full_paper(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime, timezone
    from app.api.translate import (
        _ensure_text,
        _get_or_create_translation,
        _read_translation,
        _translation_out,
    )
    from app.models.paper_translation import (
        PaperTranslationMode,
        PaperTranslationStatus,
    )
    from app.providers.base import ProviderError
    from app.providers.translation import translate_text
    from app.utils.pdf_text import (
        paper_body_path,
        translation_chunks,
        translation_path,
    )

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})

    target = (args.get("target_lang") or "zh").strip() or "zh"
    source = (args.get("source_lang") or "auto").strip() or "auto"
    mode = (args.get("mode") or "free").strip() or "free"
    force = bool(args.get("force"))

    row = await _get_or_create_translation(ctx.session, paper.id, target)
    if (
        _read_translation(row.translation_path)
        and row.status == PaperTranslationStatus.done
        and not force
    ):
        out = _translation_out(row)
        return ToolResult(
            True,
            f"已复用缓存翻译（{out.char_count or 0} 字符）。",
            {"paper_id": pid, "status": out.status, "char_count": out.char_count},
        )

    try:
        extracted = _ensure_text(paper)
    except Exception as e:
        detail = getattr(e, "detail", None) or str(e)
        return ToolResult(False, f"无法抽取正文：{detail}", {"paper_id": pid})

    row.source_lang = source
    row.target_lang = target
    row.mode = PaperTranslationMode(mode)
    row.status = PaperTranslationStatus.running
    row.body_text_path = str(paper_body_path(paper.id).resolve())
    row.error_message = None
    row.updated_at = datetime.now(timezone.utc)
    await ctx.session.commit()

    try:
        parts: list[str] = []
        for chunk in translation_chunks(extracted.content):
            parts.append(
                await translate_text(
                    chunk, mode=mode, source_lang=source, target_lang=target
                )
            )
        translated = "\n\n".join(parts).strip()
        out_path = translation_path(paper.id, target)
        out_path.write_text(translated, encoding="utf-8")
        row.translation_path = str(out_path.resolve())
        row.char_count = len(translated)
        row.status = PaperTranslationStatus.done
        row.error_message = None
        row.updated_at = datetime.now(timezone.utc)
        await ctx.session.commit()
        return ToolResult(
            True,
            f"翻译完成（{len(translated)} 字符，保存至落库）。",
            {
                "paper_id": pid,
                "target_lang": target,
                "char_count": len(translated),
                "status": "done",
            },
        )
    except ProviderError as e:
        row.status = PaperTranslationStatus.failed
        row.error_message = str(e)
        row.updated_at = datetime.now(timezone.utc)
        await ctx.session.commit()
        return ToolResult(False, f"翻译失败（provider）：{e}", {"paper_id": pid})
    except Exception as e:
        row.status = PaperTranslationStatus.failed
        row.error_message = str(e)
        row.updated_at = datetime.now(timezone.utc)
        await ctx.session.commit()
        return ToolResult(False, f"翻译失败：{e}", {"paper_id": pid})


async def _tool_retry_task(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.tasks import (
        _background_analyze,
        _background_download,
        _background_preprocess,
        _background_search,
        _background_vectorize,
    )

    tid = str(args.get("task_id") or "").strip()
    if not tid:
        return ToolResult(False, "缺少 task_id。", {"error": "missing_task_id"})
    task = await ctx.session.get(AgentTask, tid)
    if task is None:
        return ToolResult(False, f"任务不存在：{tid}", {"task_id": tid})
    if task.status != TaskStatus.failed:
        return ToolResult(
            False,
            f"仅 failed 任务可重试，当前 {task.status.value}。",
            {"task_id": tid, "status": task.status.value},
        )

    task.status = TaskStatus.pending
    task.error_message = None
    task.output_data = None
    task.started_at = None
    task.finished_at = None
    await ctx.session.commit()

    inp = task.input_data or {}
    if task.task_type == TaskType.search:
        _fire_and_forget(_background_search(task.id), label="_background_search")
    elif task.task_type == TaskType.download:
        await enqueue_download(task.id)
    elif task.task_type == TaskType.analyze:
        _fire_and_forget(_background_analyze(task.id), label="_background_analyze")
    elif task.task_type == TaskType.preprocess:
        _fire_and_forget(_background_preprocess(task.id), label="_background_preprocess")
    elif task.task_type == TaskType.vectorize:
        pid = str(inp.get("paper_id") or task.related_paper_id or "")
        if not pid:
            return ToolResult(False, "向量化任务缺少 paper_id。", {"task_id": tid})
        await enqueue_vectorize_task(task.id, pid)
    elif task.task_type == TaskType.graph:
        from app.api.graph import _run_graph_task

        pid = str(inp.get("paper_id") or task.related_paper_id or "")
        if not pid:
            return ToolResult(False, "图谱任务缺少 paper_id。", {"task_id": tid})
        await enqueue_graph_task(task.id, pid)
    else:
        return ToolResult(
            False,
            f"不支持重试的任务类型：{task.task_type.value}",
            {"task_id": tid},
        )

    return ToolResult(
        True,
        f"已重新入队任务 {tid}（{task.task_type.value}）。",
        {"task_id": tid, "task_type": task.task_type.value},
    )


async def _tool_cancel_task(ctx: AgentContext, args: dict) -> ToolResult:
    tid = str(args.get("task_id") or "").strip()
    if not tid:
        return ToolResult(False, "缺少 task_id。", {"error": "missing_task_id"})
    task = await ctx.session.get(AgentTask, tid)
    if task is None:
        return ToolResult(False, f"任务不存在：{tid}", {"task_id": tid})
    was_running = task.status == TaskStatus.running
    task_type = task.task_type.value
    await ctx.session.delete(task)
    await ctx.session.commit()
    note = "（注意：运行中任务后台进程不会被中断，只是删除了记录）" if was_running else ""
    return ToolResult(
        True,
        f"已删除任务记录 {tid}（{task_type}）。{note}",
        {"task_id": tid, "was_running": was_running},
    )


async def _tool_rename_conversation(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime, timezone
    from app.models.conversation import Conversation

    conv_id = str(args.get("conversation_id") or "").strip()
    title = str(args.get("title") or "").strip()
    if not conv_id:
        return ToolResult(False, "缺少 conversation_id。", {"error": "missing_conversation_id"})
    if not title:
        return ToolResult(False, "标题不能为空。", {"error": "empty_title"})
    conv = await ctx.session.get(Conversation, conv_id)
    if conv is None:
        return ToolResult(False, f"会话不存在：{conv_id}", {"conversation_id": conv_id})
    old = conv.title
    conv.title = title
    conv.updated_at = datetime.now(timezone.utc)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"会话标题已从「{old}」改为「{title}」。",
        {"conversation_id": conv_id, "old_title": old, "new_title": title},
    )


# ---------- Phase D: destructive tools (require confirmed=true) ----------

async def _tool_delete_conversation(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.conversation import Conversation

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除会话不可恢复。请先告知用户该会话标题与消息条数，得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    conv_id = str(args.get("conversation_id") or "").strip()
    if not conv_id:
        return ToolResult(False, "缺少 conversation_id。", {"error": "missing_conversation_id"})
    conv = await ctx.session.get(Conversation, conv_id)
    if conv is None:
        return ToolResult(False, f"会话不存在：{conv_id}", {"conversation_id": conv_id})
    title = conv.title
    await ctx.session.delete(conv)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已永久删除会话「{title}」及全部消息。",
        {"conversation_id": conv_id, "title": title},
    )


async def _tool_delete_graph_entity(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import delete as _sa_delete
    from app.models.graph import GraphEntity, GraphRelation

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除图谱节点不可恢复，且会一并清除该节点的所有关系。请先描述该节点含义，得到用户确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    eid = str(args.get("entity_id") or "").strip()
    if not eid:
        return ToolResult(False, "缺少 entity_id。", {"error": "missing_entity_id"})
    entity = await ctx.session.get(GraphEntity, eid)
    if entity is None:
        return ToolResult(False, f"实体不存在：{eid}", {"entity_id": eid})
    name = entity.name
    await ctx.session.execute(
        _sa_delete(GraphRelation).where(
            (GraphRelation.source_id == eid) | (GraphRelation.target_id == eid)
        )
    )
    await ctx.session.delete(entity)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已永久删除图谱节点「{name}」及其关联关系。",
        {"entity_id": eid, "name": name},
    )


async def _tool_force_paper_status(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime, timezone
    from app.api.papers import _move_pending_to_vectorize_job, _run_preprocess_and_vectorize

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "强制改写文献状态会触发后续流水线，请先说明改成什么状态、有何影响，得到用户确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    pid = str(args.get("paper_id") or "").strip()
    status_raw = str(args.get("status") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    if not status_raw:
        return ToolResult(False, "缺少 status。", {"error": "missing_status"})
    try:
        new_status = PaperStatus(status_raw)
    except ValueError:
        return ToolResult(
            False,
            f"未知状态：{status_raw}。可选 found/downloaded/analyzing/pending_review/preprocessing/vectorized/rejected/failed。",
            {"error": "invalid_status"},
        )

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})

    prev = paper.status
    paper.status = new_status
    paper.updated_at = datetime.now(timezone.utc)
    await ctx.session.commit()

    triggered: list[str] = []
    if prev == PaperStatus.pending_review and new_status == PaperStatus.preprocessing:
        _fire_and_forget(asyncio.to_thread(_move_pending_to_vectorize_job, pid), label="_move_pending_to_vectorize_job")
        triggered.append("move_pending_to_vectorize")
    if new_status == PaperStatus.preprocessing:
        await enqueue_preprocess_vectorize(pid)
        triggered.append("preprocess_and_vectorize")

    note = ("，已触发后续：" + ", ".join(triggered)) if triggered else ""
    return ToolResult(
        True,
        f"《{paper.title or pid}》状态 {prev.value} → {new_status.value}{note}。",
        {
            "paper_id": pid,
            "prev_status": prev.value,
            "new_status": new_status.value,
            "triggered": triggered,
        },
    )


# ---------- Phase C: configuration tools (write to .env, with backup + rollback) ----------

# 后端 .env 路径与 config_api 共享。
from pathlib import Path as _Path  # noqa: E402

_BACKEND_ROOT = _Path(__file__).resolve().parent.parent.parent
_ENV_PATH = _BACKEND_ROOT / ".env"


async def _apply_provider_env(
    updates: dict[str, str],
    *,
    probe: str,
) -> dict[str, Any]:
    """共享：调 safe_apply_env_updates 注入 reload/clear/probe 闭包。"""
    from app.config import reload_settings
    from app.providers.registry import (
        clear_provider_caches,
        get_embed_provider,
        get_llm_provider,
        get_rerank_provider,
    )
    from app.utils.env_file import safe_apply_env_updates

    async def _probe_llm() -> Any:
        return await get_llm_provider().chat([{"role": "user", "content": "hi"}])

    async def _probe_embed() -> Any:
        return await get_embed_provider().embed(["test"])

    async def _probe_rerank() -> Any:
        return await get_rerank_provider().rerank("q", ["a", "b"], top_n=2)

    probe_map = {
        "llm": _probe_llm,
        "embed": _probe_embed,
        "rerank": _probe_rerank,
    }
    pc = probe_map.get(probe)

    return await safe_apply_env_updates(
        _ENV_PATH,
        updates,
        probe=probe,  # type: ignore[arg-type]
        reload_settings=reload_settings,
        clear_provider_caches=clear_provider_caches,
        probe_callable=pc,
    )


async def _tool_switch_llm_provider(ctx: AgentContext, args: dict) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "改 LLM 会影响整个系统。请先告知用户改成什么 provider/model，得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    provider = str(args.get("provider") or "").strip().lower()
    model = str(args.get("model") or "").strip()
    api_key = str(args.get("api_key") or "").strip()
    base_url = str(args.get("base_url") or "").strip()
    conn_mode = str(args.get("connection_mode") or "official_api").strip()
    if conn_mode not in ("official_api", "custom_gateway"):
        return ToolResult(False, f"connection_mode 非法：{conn_mode}", {"error": "bad_connection_mode"})
    if not provider or not model:
        return ToolResult(False, "缺少 provider 或 model。", {"error": "missing_args"})

    updates: dict[str, str] = {
        "LLM_PROVIDER": provider,
        "LLM_CONNECTION_MODE": conn_mode,
        "LLM_MODEL": model,
        "LLM_BASE_URL": base_url,
    }
    if api_key:
        updates["LLM_API_KEY"] = api_key

    res = await _apply_provider_env(updates, probe="llm")
    if not res["ok"]:
        return ToolResult(
            False,
            f"切换失败已回滚：{res['error']}",
            {"rolled_back": True, "backup_path": res.get("backup_path"), "error": res["error"]},
        )
    return ToolResult(
        True,
        f"LLM 已切换为 {provider} / {model}，自检通过。备份：{res.get('backup_path')}",
        {"provider": provider, "model": model, "backup_path": res.get("backup_path")},
    )


async def _tool_switch_embed_provider(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import func as _func, or_ as _or
    from app.config import get_settings as _gs
    from app.rag.collection_names import (
        chunks_collection_for,
        memory_collection_for,
    )

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "改 Embedding 会影响向量化与 RAG。请先告知用户改成什么 provider/model，得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    provider = str(args.get("provider") or "").strip().lower()
    model = str(args.get("model") or "").strip()
    api_key = str(args.get("api_key") or "").strip()
    base_url = str(args.get("base_url") or "").strip()
    conn_mode = str(args.get("connection_mode") or "official_api").strip()
    if conn_mode not in ("official_api", "custom_gateway"):
        return ToolResult(False, f"connection_mode 非法：{conn_mode}", {"error": "bad_connection_mode"})
    if not provider or not model:
        return ToolResult(False, "缺少 provider 或 model。", {"error": "missing_args"})

    # 切换前预探：统计将变成"过期向量"的论文（embed_provider/model != 新值）
    prev = _gs()
    prev_provider = (prev.EMBED_PROVIDER or "").strip().lower() or None
    prev_model = (prev.EMBED_MODEL or "").strip() or None
    same_target = prev_provider == provider and prev_model == model

    rs = await ctx.session.execute(
        select(_func.count(Paper.id)).where(Paper.status == PaperStatus.vectorized)
    )
    total_vectorized = int(rs.scalar() or 0)
    rs2 = await ctx.session.execute(
        select(_func.count(Paper.id))
        .where(Paper.status == PaperStatus.vectorized)
        .where(
            _or(
                Paper.embed_provider == None,  # noqa: E711  legacy 行
                Paper.embed_provider != provider,
                Paper.embed_model != model,
            )
        )
    )
    will_be_stale = 0 if same_target else int(rs2.scalar() or 0)

    updates: dict[str, str] = {
        "EMBED_PROVIDER": provider,
        "EMBED_CONNECTION_MODE": conn_mode,
        "EMBED_MODEL": model,
        "EMBED_BASE_URL": base_url,
    }
    if api_key:
        updates["EMBED_API_KEY"] = api_key

    res = await _apply_provider_env(updates, probe="embed")
    if not res["ok"]:
        return ToolResult(
            False,
            f"切换失败已回滚：{res['error']}",
            {"rolled_back": True, "backup_path": res.get("backup_path"), "error": res["error"]},
        )

    new_chunks = chunks_collection_for(provider, model)
    new_memory = memory_collection_for(provider, model)
    summary = f"Embedding 已切换为 {provider} / {model}，自检通过。"
    summary += f"\n新文献集合：{new_chunks}；新记忆集合：{new_memory}（首次写入时自动建）。"
    if will_be_stale > 0:
        summary += (
            f"\n⚠ 库里 {will_be_stale} / {total_vectorized} 篇用旧 embed 模型向量化，"
            "在新模型下不会出现在 RAG 检索结果中，可对这些论文重新调 ingest_paper 重做向量化。"
        )
    elif total_vectorized > 0 and same_target:
        summary += f"\n（目标 provider/model 未变，{total_vectorized} 篇向量仍直接可用。）"
    summary += f"\n备份：{res.get('backup_path')}"

    return ToolResult(
        True,
        summary,
        {
            "provider": provider,
            "model": model,
            "new_chunks_collection": new_chunks,
            "new_memory_collection": new_memory,
            "prev_provider": prev_provider,
            "prev_model": prev_model,
            "will_be_stale": will_be_stale,
            "total_vectorized": total_vectorized,
            "backup_path": res.get("backup_path"),
        },
    )


async def _tool_update_rag_settings(ctx: AgentContext, args: dict) -> ToolResult:
    from app.rag.rag_settings import clamp_rag_top_k

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "更改 RAG 设置请先告知用户具体改动，得到确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    top_k_raw = args.get("top_k")
    use_rerank_raw = args.get("use_rerank")
    if top_k_raw is None and use_rerank_raw is None:
        return ToolResult(False, "请至少提供 top_k 或 use_rerank。", {"error": "no_change"})

    updates: dict[str, str] = {}
    parts: list[str] = []
    if top_k_raw is not None:
        try:
            top_k = clamp_rag_top_k(int(top_k_raw))
        except (TypeError, ValueError):
            return ToolResult(False, f"top_k 非整数：{top_k_raw}", {"error": "bad_top_k"})
        updates["RAG_TOP_K"] = str(top_k)
        parts.append(f"top_k={top_k}")
    if use_rerank_raw is not None:
        updates["RAG_USE_RERANK"] = "true" if bool(use_rerank_raw) else "false"
        parts.append(f"use_rerank={'true' if use_rerank_raw else 'false'}")

    res = await _apply_provider_env(updates, probe="none")
    if not res["ok"]:
        return ToolResult(
            False,
            f"RAG 设置写入失败已回滚：{res['error']}",
            {"rolled_back": True, "backup_path": res.get("backup_path"), "error": res["error"]},
        )
    return ToolResult(
        True,
        "RAG 设置已更新：" + "，".join(parts) + f"。备份：{res.get('backup_path')}",
        {"changed": updates, "backup_path": res.get("backup_path")},
    )


async def _tool_update_translation_provider(ctx: AgentContext, args: dict) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "切换翻译引擎请先告知用户改成哪种，得到确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    provider = str(args.get("provider") or "").strip().lower()
    if provider not in ("google", "bing", "baidu", "libretranslate"):
        return ToolResult(
            False,
            "provider 须为 google | bing | baidu | libretranslate。",
            {"error": "bad_provider"},
        )

    updates: dict[str, str] = {
        "FREE_TRANSLATE_PROVIDER": provider,
        "FREE_TRANSLATE_BASE_URL": str(args.get("libretranslate_base_url") or "").strip()
        or "https://libretranslate.com",
    }
    if str(args.get("libretranslate_api_key") or "").strip():
        updates["FREE_TRANSLATE_API_KEY"] = str(args["libretranslate_api_key"]).strip()
    if str(args.get("baidu_app_id") or "").strip():
        updates["BAIDU_FANYI_APP_ID"] = str(args["baidu_app_id"]).strip()
    if str(args.get("baidu_secret_key") or "").strip():
        updates["BAIDU_FANYI_SECRET_KEY"] = str(args["baidu_secret_key"]).strip()

    res = await _apply_provider_env(updates, probe="none")
    if not res["ok"]:
        return ToolResult(
            False,
            f"切换失败已回滚：{res['error']}",
            {"rolled_back": True, "backup_path": res.get("backup_path"), "error": res["error"]},
        )
    return ToolResult(
        True,
        f"翻译引擎已切换为 {provider}。备份：{res.get('backup_path')}",
        {"provider": provider, "backup_path": res.get("backup_path")},
    )


async def _tool_run_system_self_check(ctx: AgentContext, args: dict) -> ToolResult:
    import time as _time
    from app.config import embed_is_ready, get_settings, llm_is_ready, reload_settings
    from app.providers.registry import (
        clear_provider_caches,
        get_embed_provider,
        get_llm_provider,
        get_rerank_provider,
    )

    kind = (str(args.get("provider_type") or "all").strip().lower()) or "all"
    if kind not in ("llm", "embed", "rerank", "all"):
        return ToolResult(False, f"provider_type 非法：{kind}", {"error": "bad_kind"})

    try:
        reload_settings()
        clear_provider_caches()
    except Exception:
        pass
    cfg = get_settings()

    async def _check_llm() -> dict[str, Any]:
        t0 = _time.perf_counter()
        if not llm_is_ready(cfg):
            return {"ok": False, "latency_ms": 0, "error": "LLM 未就绪（缺 Key 或 Base URL）"}
        try:
            await get_llm_provider().chat([{"role": "user", "content": "hi"}])
            return {"ok": True, "latency_ms": int((_time.perf_counter() - t0) * 1000)}
        except Exception as e:
            return {"ok": False, "latency_ms": int((_time.perf_counter() - t0) * 1000), "error": str(e)}

    async def _check_embed() -> dict[str, Any]:
        t0 = _time.perf_counter()
        if not embed_is_ready(cfg):
            return {"ok": False, "latency_ms": 0, "error": "Embedding 未就绪"}
        try:
            await get_embed_provider().embed(["test"])
            return {"ok": True, "latency_ms": int((_time.perf_counter() - t0) * 1000)}
        except Exception as e:
            return {"ok": False, "latency_ms": int((_time.perf_counter() - t0) * 1000), "error": str(e)}

    async def _check_rerank() -> dict[str, Any]:
        t0 = _time.perf_counter()
        try:
            rr = get_rerank_provider()
            await rr.rerank("q", ["a", "b"], top_n=2)
            return {"ok": True, "latency_ms": int((_time.perf_counter() - t0) * 1000)}
        except Exception as e:
            return {"ok": False, "latency_ms": int((_time.perf_counter() - t0) * 1000), "error": str(e)}

    results: dict[str, Any] = {}
    if kind in ("llm", "all"):
        results["llm"] = await _check_llm()
    if kind in ("embed", "all"):
        results["embed"] = await _check_embed()
    if kind in ("rerank", "all"):
        results["rerank"] = await _check_rerank()

    parts: list[str] = []
    all_ok = True
    for k, v in results.items():
        ok = bool(v.get("ok"))
        all_ok = all_ok and ok
        if ok:
            parts.append(f"{k} ✓ {v.get('latency_ms', 0)}ms")
        else:
            parts.append(f"{k} ✗ {v.get('error', '')}")
    summary = "自检：" + " | ".join(parts)
    return ToolResult(all_ok, summary, {"checks": results})


# ---------- Layer 2: long-term memory tools ----------

async def _tool_remember(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import save_memory
    from app.models.agent_memory import MemoryKind

    content = str(args.get("content") or "").strip()
    if not content:
        return ToolResult(False, "content 不能为空。", {"error": "empty_content"})
    kind = str(args.get("kind") or "note").strip().lower()
    try:
        MemoryKind(kind)
    except ValueError:
        return ToolResult(
            False,
            f"未知 kind：{kind}。可选 fact|preference|goal|note。",
            {"error": "bad_kind"},
        )
    raw_tags = args.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    try:
        confidence = float(args.get("confidence", 0.8))
    except (TypeError, ValueError):
        confidence = 0.8
    pinned = bool(args.get("pinned"))

    try:
        mem = await save_memory(
            ctx.session,
            content=content,
            kind=kind,
            tags=tags,
            source_conversation_id=ctx.conversation_id,
            confidence=confidence,
            pinned=pinned,
        )
    except Exception as e:
        return ToolResult(False, f"写入记忆失败：{e}", {"error": str(e)})

    vec_note = "（已向量化）" if mem.vector_id else "（未向量化，Embedding 可能未配置）"
    pin_note = "，已固定" if mem.pinned else ""
    return ToolResult(
        True,
        f"已记住 [{mem.kind.value}] {mem.content[:60]}{pin_note}{vec_note}。id={mem.id}",
        {
            "memory_id": mem.id,
            "kind": mem.kind.value,
            "content": mem.content,
            "tags": list(mem.tags or []),
            "pinned": mem.pinned,
            "vectorized": bool(mem.vector_id),
        },
    )


async def _tool_recall(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import mark_memories_used, search_memories

    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult(False, "query 不能为空。", {"error": "empty_query"})
    kind = args.get("kind")
    limit = max(1, min(int(args.get("limit") or 5), 20))
    min_score = args.get("min_score")
    try:
        hits = await search_memories(
            ctx.session,
            query=query,
            kind=kind,
            limit=limit,
            min_score=float(min_score) if min_score is not None else None,
        )
    except Exception as e:
        return ToolResult(False, f"检索记忆失败：{e}", {"error": str(e)})

    if not hits:
        return ToolResult(
            True,
            f"未检索到与「{query}」相关的长期记忆。",
            {"query": query, "memories": []},
        )

    items = [
        {
            "memory_id": m.id,
            "kind": m.kind.value,
            "content": m.content,
            "tags": list(m.tags or []),
            "score": round(sc, 3),
            "pinned": m.pinned,
        }
        for m, sc in hits
    ]
    await mark_memories_used(ctx.session, [m.id for m, _ in hits])
    return ToolResult(
        True,
        f"召回 {len(items)} 条记忆。",
        {"query": query, "memories": items},
    )


async def _tool_list_memories(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import list_memories

    kind = args.get("kind")
    limit = max(1, min(int(args.get("limit") or 30), 100))
    pinned_only = bool(args.get("pinned_only"))
    rows = await list_memories(ctx.session, kind=kind, limit=limit, pinned_only=pinned_only)
    items = [
        {
            "memory_id": m.id,
            "kind": m.kind.value,
            "content": m.content[:300],
            "tags": list(m.tags or []),
            "pinned": m.pinned,
            "confidence": m.confidence,
            "updated_at": m.updated_at.isoformat() if m.updated_at else None,
        }
        for m in rows
    ]
    return ToolResult(
        True,
        f"共 {len(items)} 条长期记忆"
        + (" (仅固定)" if pinned_only else "")
        + (f" / kind={kind}" if kind else "")
        + "。",
        {"memories": items},
    )


async def _tool_forget_memory(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import delete_memory

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除长期记忆不可恢复。请先告知用户具体内容（用 list_memories 或 recall 列出），用户明确同意后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    mid = str(args.get("memory_id") or "").strip()
    if not mid:
        return ToolResult(False, "缺少 memory_id。", {"error": "missing_memory_id"})
    mem = await delete_memory(ctx.session, mid)
    if mem is None:
        return ToolResult(False, f"记忆不存在：{mid}", {"memory_id": mid})
    return ToolResult(
        True,
        f"已删除记忆 [{mem.kind.value}] {mem.content[:60]}。",
        {"memory_id": mid, "kind": mem.kind.value, "content": mem.content},
    )


async def _tool_pin_memory(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import pin_memory

    mid = str(args.get("memory_id") or "").strip()
    if not mid:
        return ToolResult(False, "缺少 memory_id。", {"error": "missing_memory_id"})
    pinned = bool(args.get("pinned"))
    mem = await pin_memory(ctx.session, mid, pinned)
    if mem is None:
        return ToolResult(False, f"记忆不存在：{mid}", {"memory_id": mid})
    return ToolResult(
        True,
        f"记忆 {mid} 已{'固定' if pinned else '取消固定'}。",
        {"memory_id": mid, "pinned": mem.pinned},
    )


# ---------- Layer 4: self-introspection tools (read-only) ----------

async def _tool_get_recent_errors(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime, timedelta, timezone
    from app.models.agent_interaction import ChatAgentEvent

    try:
        window = max(1, min(int(args.get("window_minutes") or 60), 1440))
    except (TypeError, ValueError):
        window = 60
    try:
        limit = max(1, min(int(args.get("limit") or 20), 100))
    except (TypeError, ValueError):
        limit = 20
    since = datetime.now(timezone.utc) - timedelta(minutes=window)

    # 失败任务
    task_stmt = (
        select(AgentTask)
        .where(AgentTask.status == TaskStatus.failed)
        .where(AgentTask.finished_at >= since)
        .order_by(AgentTask.finished_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(task_stmt)
    failed_tasks = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "related_paper_id": t.related_paper_id,
            "error_message": t.error_message,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        }
        for t in rs.scalars().all()
    ]

    # 失败的 agent 事件
    evt_stmt = (
        select(ChatAgentEvent)
        .where(ChatAgentEvent.status == "failed")
        .where(ChatAgentEvent.created_at >= since)
        .order_by(ChatAgentEvent.created_at.desc())
        .limit(limit)
    )
    rs2 = await ctx.session.execute(evt_stmt)
    failed_events = [
        {
            "event_id": e.id,
            "conversation_id": e.conversation_id,
            "event_type": e.event_type.value,
            "title": e.title,
            "payload": e.payload or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in rs2.scalars().all()
    ]

    summary = (
        f"最近 {window} 分钟：失败任务 {len(failed_tasks)} 条，失败事件 {len(failed_events)} 条。"
    )
    if not failed_tasks and not failed_events:
        summary = f"最近 {window} 分钟内没有失败事件。"
    return ToolResult(
        True,
        summary,
        {
            "window_minutes": window,
            "failed_tasks": failed_tasks,
            "failed_events": failed_events,
        },
    )


async def _tool_get_agent_events(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.agent_interaction import ChatAgentEvent

    conv_id = (str(args.get("conversation_id") or "").strip()) or None
    try:
        limit = max(1, min(int(args.get("limit") or 20), 100))
    except (TypeError, ValueError):
        limit = 20
    status = (str(args.get("status") or "").strip()) or None

    stmt = select(ChatAgentEvent).order_by(ChatAgentEvent.created_at.desc()).limit(limit)
    if conv_id:
        stmt = stmt.where(ChatAgentEvent.conversation_id == conv_id)
    if status:
        stmt = stmt.where(ChatAgentEvent.status == status)
    rs = await ctx.session.execute(stmt)
    items = [
        {
            "event_id": e.id,
            "conversation_id": e.conversation_id,
            "event_type": e.event_type.value,
            "title": e.title,
            "status": e.status,
            "payload": e.payload or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in rs.scalars().all()
    ]
    return ToolResult(
        True,
        f"返回 {len(items)} 条 agent 事件"
        + (f"（conversation={conv_id}）" if conv_id else "")
        + (f"，status={status}" if status else "")
        + "。",
        {"events": items},
    )


async def _tool_check_pipeline_health(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import func as _func

    try:
        stuck_minutes = max(1, min(int(args.get("stuck_minutes") or 30), 1440))
    except (TypeError, ValueError):
        stuck_minutes = 30
    stuck_since = datetime.now(timezone.utc) - timedelta(minutes=stuck_minutes)

    # 任务按 status + type 聚合
    rs = await ctx.session.execute(
        select(AgentTask.task_type, AgentTask.status, _func.count(AgentTask.id))
        .group_by(AgentTask.task_type, AgentTask.status)
    )
    by_type_status: dict[str, dict[str, int]] = {}
    totals = {"pending": 0, "running": 0, "success": 0, "failed": 0}
    for ttype, st, n in rs.all():
        ts_name = ttype.value if hasattr(ttype, "value") else str(ttype)
        st_name = st.value if hasattr(st, "value") else str(st)
        by_type_status.setdefault(ts_name, {})[st_name] = int(n)
        totals[st_name] = totals.get(st_name, 0) + int(n)

    # stuck = 运行中且 started_at 在阈值之前
    stuck_stmt = (
        select(AgentTask)
        .where(AgentTask.status == TaskStatus.running)
        .where(AgentTask.started_at != None)  # noqa: E711
        .where(AgentTask.started_at <= stuck_since)
        .order_by(AgentTask.started_at.asc())
        .limit(20)
    )
    rs2 = await ctx.session.execute(stuck_stmt)
    stuck = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "related_paper_id": t.related_paper_id,
            "started_at": t.started_at.isoformat() if t.started_at else None,
        }
        for t in rs2.scalars().all()
    ]

    # paper 状态分布
    rs3 = await ctx.session.execute(
        select(Paper.status, _func.count(Paper.id)).group_by(Paper.status)
    )
    paper_status = {
        (st.value if hasattr(st, "value") else str(st)): int(n)
        for st, n in rs3.all()
    }

    # 用旧 embed 模型向量化的论文（与当前 EMBED_PROVIDER/MODEL 不符）
    from app.config import get_settings as _gs2
    from sqlalchemy import or_ as _or_

    cur = _gs2()
    cur_p = (cur.EMBED_PROVIDER or "").strip().lower() or None
    cur_m = (cur.EMBED_MODEL or "").strip() or None
    rs4 = await ctx.session.execute(
        select(_func.count(Paper.id))
        .where(Paper.status == PaperStatus.vectorized)
        .where(
            _or_(
                Paper.embed_provider == None,  # noqa: E711
                Paper.embed_provider != cur_p,
                Paper.embed_model != cur_m,
            )
        )
        if cur_p and cur_m
        else select(_func.count(Paper.id)).where(Paper.status == PaperStatus.vectorized)
    )
    stale_count = int(rs4.scalar() or 0) if (cur_p and cur_m) else 0

    summary = (
        f"任务：pending {totals.get('pending', 0)} / running {totals.get('running', 0)} "
        f"/ success {totals.get('success', 0)} / failed {totals.get('failed', 0)}；"
        f"疑似卡住（>{stuck_minutes}min）{len(stuck)} 条；"
        f"papers 状态：{paper_status}"
    )
    if cur_p and cur_m and stale_count > 0:
        summary += (
            f"；⚠ {stale_count} 篇用旧 embed 模型向量化"
            f"（当前是 {cur_p}/{cur_m}），不在新 RAG 检索结果里"
        )

    return ToolResult(
        True,
        summary,
        {
            "tasks_by_type_status": by_type_status,
            "task_totals": totals,
            "stuck_tasks": stuck,
            "stuck_threshold_minutes": stuck_minutes,
            "papers_by_status": paper_status,
            "current_embed": {"provider": cur_p, "model": cur_m},
            "stale_vectorized_papers": stale_count,
        },
    )


async def _tool_inspect_qdrant_collection(ctx: AgentContext, args: dict) -> ToolResult:
    from qdrant_client import AsyncQdrantClient
    from app.config import get_settings as _gs
    from app.rag.collection_names import (
        current_chunks_collection,
        current_memory_collection,
    )

    settings = _gs()
    requested = (str(args.get("collection") or "").strip()) or None
    chunks_base = settings.QDRANT_COLLECTION
    memory_base = settings.QDRANT_MEMORY_COLLECTION
    current_chunks = current_chunks_collection()
    current_memory = current_memory_collection()

    client = AsyncQdrantClient(url=settings.QDRANT_URL)
    try:
        try:
            cols = await client.get_collections()
            existing_names = [c.name for c in cols.collections]
        except Exception as e:
            return ToolResult(False, f"无法连接 Qdrant：{e}", {"error": str(e)})

        if requested:
            targets = [requested]
        else:
            # 列出所有 chunks_* / memory_* 形式的集合，加上 base / current 兜底
            targets_set = set()
            for n in existing_names:
                if n == chunks_base or n.startswith(chunks_base + "_"):
                    targets_set.add(n)
                if n == memory_base or n.startswith(memory_base + "_"):
                    targets_set.add(n)
            targets_set.update({chunks_base, memory_base, current_chunks, current_memory})
            targets = sorted(targets_set)

        info_out: list[dict[str, Any]] = []
        for name in targets:
            entry: dict[str, Any] = {
                "collection": name,
                "exists": name in existing_names,
                "is_current_chunks": name == current_chunks,
                "is_current_memory": name == current_memory,
            }
            if name in existing_names:
                try:
                    inf = await client.get_collection(collection_name=name)
                    cfg = inf.config
                    params = getattr(cfg, "params", None)
                    vec_cfg = getattr(params, "vectors", None) if params else None
                    dim = getattr(vec_cfg, "size", None) if vec_cfg else None
                    distance = (
                        getattr(vec_cfg, "distance", None)
                        if vec_cfg
                        else None
                    )
                    entry.update(
                        {
                            "vectors_count": getattr(inf, "vectors_count", None),
                            "points_count": getattr(inf, "points_count", None),
                            "indexed_count": getattr(inf, "indexed_vectors_count", None),
                            "status": str(getattr(inf, "status", "")),
                            "dim": dim,
                            "distance": str(distance) if distance else None,
                        }
                    )
                except Exception as e:
                    entry["error"] = str(e)
            info_out.append(entry)
    finally:
        await client.close()

    parts = []
    for e in info_out:
        flag = ""
        if e.get("is_current_chunks"):
            flag = "★chunks"
        elif e.get("is_current_memory"):
            flag = "★memory"
        if not e["exists"]:
            parts.append(f"{e['collection']}=不存在{(' '+flag) if flag else ''}")
        else:
            parts.append(
                f"{e['collection']}={e.get('points_count', '?')}点/dim={e.get('dim', '?')}"
                f"{(' '+flag) if flag else ''}"
            )
    return ToolResult(
        True,
        "Qdrant：" + " | ".join(parts) if parts else "Qdrant 未发现相关集合",
        {
            "current_chunks": current_chunks,
            "current_memory": current_memory,
            "collections": info_out,
        },
    )


async def _tool_tail_backend_logs(ctx: AgentContext, args: dict) -> ToolResult:
    from app.utils.logger import get_log_file_path

    log_path = get_log_file_path()
    if log_path is None:
        return ToolResult(
            False,
            "未启用日志文件副本（setup_logging 阶段创建文件失败）。",
            {"error": "no_log_file"},
        )
    if not log_path.is_file():
        return ToolResult(
            True,
            f"日志文件还不存在（{log_path}）；最近无写入。",
            {"path": str(log_path), "lines": []},
        )

    try:
        lines_n = max(1, min(int(args.get("lines") or 100), 1000))
    except (TypeError, ValueError):
        lines_n = 100
    level = (str(args.get("level") or "").strip().upper()) or None
    grep = (str(args.get("grep") or "")).strip() or None

    try:
        # 简单实现：读尾部 ~ lines_n * 200 字节，再切行；避免读全文件
        approx_bytes = max(8192, lines_n * 200)
        with log_path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - approx_bytes))
            data = f.read()
        text = data.decode("utf-8", errors="replace")
        all_lines = text.splitlines()
        if level:
            all_lines = [ln for ln in all_lines if f" {level} " in ln]
        if grep:
            all_lines = [ln for ln in all_lines if grep in ln]
        tail = all_lines[-lines_n:]
    except Exception as e:
        return ToolResult(False, f"读取日志失败：{e}", {"error": str(e)})

    summary = f"日志末尾 {len(tail)} 行（共匹配 {len(all_lines)} 行）。"
    return ToolResult(
        True,
        summary,
        {
            "path": str(log_path),
            "filtered_total": len(all_lines),
            "returned": len(tail),
            "lines": tail,
        },
    )


# ---------- Embed-switching convenience: revectorize & orphan cleanup ----------

async def _tool_revectorize_stale_papers(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import or_ as _or
    from app.api.papers import _run_preprocess_and_vectorize
    from app.config import get_settings as _gs
    from app.rag.collection_names import current_chunks_collection

    try:
        limit = max(1, min(int(args.get("limit") or 20), 200))
    except (TypeError, ValueError):
        limit = 20

    cfg = _gs()
    cur_p = (cfg.EMBED_PROVIDER or "").strip().lower() or None
    cur_m = (cfg.EMBED_MODEL or "").strip() or None
    cur_collection = current_chunks_collection()
    if not cur_p or not cur_m:
        return ToolResult(
            False,
            "当前 EMBED_PROVIDER / EMBED_MODEL 未配置，无法判定 stale。先在设置里配好 Embedding。",
            {"error": "embed_not_configured"},
        )

    stmt = (
        select(Paper)
        .where(Paper.status == PaperStatus.vectorized)
        .where(
            _or(
                Paper.embed_provider == None,  # noqa: E711
                Paper.embed_provider != cur_p,
                Paper.embed_model != cur_m,
                Paper.embed_collection == None,  # noqa: E711
                Paper.embed_collection != cur_collection,
            )
        )
        .order_by(Paper.updated_at.asc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    stale = list(rs.scalars().all())

    if not stale:
        return ToolResult(
            True,
            f"没有需要重做向量化的论文（当前 embed: {cur_p}/{cur_m}）。",
            {"queued": 0, "current_embed": {"provider": cur_p, "model": cur_m}},
        )

    items_preview = [
        {
            "paper_id": p.id,
            "title": (p.title or "")[:80],
            "old_embed_provider": p.embed_provider,
            "old_embed_model": p.embed_model,
        }
        for p in stale
    ]

    if not args.get("confirmed"):
        return ToolResult(
            True,
            f"[干跑] 命中 {len(stale)} 篇 stale 论文（limit={limit}）。"
            f"传 confirmed=true 才会真正排队预处理+向量化（会消耗 LLM/embed tokens）。",
            {
                "dry_run": True,
                "would_queue": len(stale),
                "current_embed": {"provider": cur_p, "model": cur_m},
                "papers": items_preview,
            },
        )

    queued: list[str] = [p.id for p in stale]

    # 旧实现是 `for p in stale: _fire_and_forget(...)`——命中几十篇就同时起几十条
    # preprocess+vectorize 流水线，全砸向 embedding/LLM API 导致限流拒绝。改为起
    # 单个后台 worker，用信号量把同时在跑的流水线数卡在 EMBED_MAX_CONCURRENCY。
    # （embed() 内部还有一道全局并发闸；这里再限制流水线数，连 LLM 预处理一起兜住。）
    pipeline_concurrency = max(1, int(getattr(cfg, "EMBED_MAX_CONCURRENCY", 3) or 3))

    async def _bounded_revectorize(paper_ids: list[str], concurrency: int) -> None:
        sem = asyncio.Semaphore(concurrency)

        async def _one(pid: str) -> None:
            async with sem:
                try:
                    await _run_preprocess_and_vectorize(pid)
                except Exception as e:  # noqa: BLE001
                    logger.warning(
                        "[revectorize_stale] paper_id=%s 预处理+向量化失败: %s", pid, e
                    )

        await asyncio.gather(*[_one(pid) for pid in paper_ids], return_exceptions=True)

    _fire_and_forget(
        _bounded_revectorize(queued, pipeline_concurrency),
        label="revectorize_stale_bounded",
    )

    return ToolResult(
        True,
        f"已为 {len(queued)} 篇 stale 论文排队预处理+向量化（embed 切换到 {cur_p}/{cur_m}）。"
        "进度可在「任务动态」或 list_tasks 看。",
        {
            "queued": len(queued),
            "paper_ids": queued,
            "current_embed": {"provider": cur_p, "model": cur_m},
            "papers": items_preview,
        },
    )


async def _tool_cleanup_orphan_collections(ctx: AgentContext, args: dict) -> ToolResult:
    from qdrant_client import AsyncQdrantClient
    from app.config import get_settings as _gs
    from app.rag.collection_names import (
        chunks_collection_for,
        current_chunks_collection,
        current_memory_collection,
    )

    kind = (str(args.get("kind") or "all").strip().lower()) or "all"
    if kind not in ("all", "chunks", "memory"):
        return ToolResult(False, f"kind 非法：{kind}（all | chunks | memory）", {"error": "bad_kind"})

    cfg = _gs()
    chunks_base = cfg.QDRANT_COLLECTION
    memory_base = cfg.QDRANT_MEMORY_COLLECTION
    current_chunks = current_chunks_collection()
    current_memory = current_memory_collection()

    # 新数据直接使用实际写入的 collection；旧行才按 provider/model 回推。
    rs = await ctx.session.execute(
        select(Paper.embed_collection, Paper.embed_provider, Paper.embed_model)
        .where(Paper.status == PaperStatus.vectorized)
        .distinct()
    )
    referenced_chunks: set[str] = {current_chunks}
    for exact_collection, prov, mdl in rs.all():
        if exact_collection:
            referenced_chunks.add(exact_collection)
        elif prov and mdl:
            referenced_chunks.add(chunks_collection_for(prov, mdl))
        else:
            # legacy 行（没记录 embed）默认指向 base 名（vector_store 老行为）
            referenced_chunks.add(chunks_base)

    client = AsyncQdrantClient(url=cfg.QDRANT_URL)
    try:
        try:
            cols = await client.get_collections()
        except Exception as e:
            return ToolResult(False, f"无法连接 Qdrant：{e}", {"error": str(e)})
        all_names = [c.name for c in cols.collections]

        chunks_orphans: list[str] = []
        memory_orphans: list[str] = []
        for name in all_names:
            is_chunk = (name == chunks_base) or name.startswith(chunks_base + "_")
            is_mem = (name == memory_base) or name.startswith(memory_base + "_")
            if is_chunk and name not in referenced_chunks:
                chunks_orphans.append(name)
            elif is_mem and name != current_memory:
                memory_orphans.append(name)

        targets: list[str] = []
        if kind in ("all", "chunks"):
            targets.extend(chunks_orphans)
        if kind in ("all", "memory"):
            targets.extend(memory_orphans)

        if not targets:
            return ToolResult(
                True,
                "没有孤儿集合可清理。",
                {
                    "referenced_chunks": sorted(referenced_chunks),
                    "current_chunks": current_chunks,
                    "current_memory": current_memory,
                    "chunks_orphans": [],
                    "memory_orphans": [],
                },
            )

        # 查每个候选集合的点数，info 里带上让用户能判断风险
        details: list[dict[str, Any]] = []
        for name in targets:
            entry: dict[str, Any] = {"collection": name, "points": None}
            try:
                inf = await client.get_collection(collection_name=name)
                entry["points"] = getattr(inf, "points_count", None)
            except Exception as e:
                entry["error"] = str(e)
            details.append(entry)

        if not args.get("confirmed"):
            return ToolResult(
                True,
                f"[干跑] 将删除 {len(targets)} 个孤儿集合（kind={kind}）。"
                "传 confirmed=true 才会真删（不可恢复）。",
                {
                    "dry_run": True,
                    "would_delete": targets,
                    "details": details,
                    "current_chunks": current_chunks,
                    "current_memory": current_memory,
                    "referenced_chunks": sorted(referenced_chunks),
                },
            )

        deleted: list[str] = []
        errors: list[dict[str, str]] = []
        for name in targets:
            try:
                await client.delete_collection(collection_name=name)
                deleted.append(name)
            except Exception as e:
                errors.append({"collection": name, "error": str(e)})

        return ToolResult(
            len(errors) == 0,
            f"已删除 {len(deleted)} 个孤儿集合"
            + (f"，{len(errors)} 个失败" if errors else "")
            + "。",
            {
                "deleted": deleted,
                "errors": errors,
                "details": details,
                "current_chunks": current_chunks,
                "current_memory": current_memory,
            },
        )
    finally:
        await client.close()


# ---------- Tier-1 capability tools: web fetch + per-conversation workspace ----------

async def _tool_fetch_url(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.web_fetch import fetch_url

    url = str(args.get("url") or "").strip()
    if not url:
        return ToolResult(False, "缺少 url。", {"error": "missing_url"})
    extract = (str(args.get("extract") or "auto").strip().lower()) or "auto"
    if extract not in ("auto", "text", "html"):
        return ToolResult(False, f"extract 非法：{extract}", {"error": "bad_extract"})
    max_chars = args.get("max_chars")
    try:
        max_chars_int = int(max_chars) if max_chars is not None else None
    except (TypeError, ValueError):
        return ToolResult(False, f"max_chars 非整数：{max_chars}", {"error": "bad_max_chars"})

    try:
        out = await fetch_url(url, max_chars=max_chars_int, extract=extract)
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})
    except Exception as e:
        return ToolResult(False, f"抓取失败：{e}", {"error": str(e)})

    summary = (
        f"{out['status_code']} {out.get('content_type','')} "
        f"{out['total_chars']} 字符"
        + ("（截断）" if out.get("chars_truncated") else "")
        + f"，方法 {out['extraction_method']}"
    )
    return ToolResult(True, summary, out)


async def _tool_workspace_list(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import list_files

    path = str(args.get("path") or "").strip()
    try:
        items = list_files(ctx.conversation_id, path)
    except (ValueError, FileNotFoundError) as e:
        return ToolResult(False, str(e), {"error": str(e)})

    out = [
        {
            "path": it.path,
            "size": it.size,
            "is_dir": it.is_dir,
            "modified_at": it.modified_at,
        }
        for it in items
    ]
    summary = f"工作区 {path or '/'} 下 {len(out)} 个条目。"
    return ToolResult(True, summary, {"path": path, "items": out})


async def _tool_workspace_read(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import read_file

    path = str(args.get("path") or "").strip()
    if not path:
        return ToolResult(False, "缺少 path。", {"error": "missing_path"})
    try:
        max_chars = max(200, min(int(args.get("max_chars") or 50_000), 200_000))
    except (TypeError, ValueError):
        max_chars = 50_000

    try:
        out = read_file(ctx.conversation_id, path, max_chars=max_chars)
    except FileNotFoundError as e:
        return ToolResult(False, str(e), {"error": "not_found", "path": path})
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})

    if not out.get("is_text"):
        return ToolResult(
            True,
            f"{path}: 二进制文件，{out['total_bytes']} 字节（不返回内容）。",
            out,
        )
    truncated = " (已截断)" if out.get("truncated") else ""
    return ToolResult(
        True,
        f"{path}: {out.get('total_chars', 0)} 字符{truncated}",
        out,
    )


async def _tool_workspace_write(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import write_file

    path = str(args.get("path") or "").strip()
    if not path:
        return ToolResult(False, "缺少 path。", {"error": "missing_path"})
    content = args.get("content")
    if content is None:
        return ToolResult(False, "缺少 content。", {"error": "missing_content"})
    if not isinstance(content, str):
        content = str(content)
    append = bool(args.get("append"))

    try:
        out = write_file(ctx.conversation_id, path, content, append=append)
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})

    verb = "追加到" if append else "写入"
    return ToolResult(
        True,
        f"已{verb} workspace 文件 {out['path']}（{out['size']} 字节）。",
        out,
    )


async def _tool_workspace_delete(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import delete_path

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除 workspace 文件不可恢复。请先告知用户具体路径，得到确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    path = str(args.get("path") or "").strip()
    if not path:
        return ToolResult(False, "缺少 path。", {"error": "missing_path"})
    try:
        out = delete_path(ctx.conversation_id, path)
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})

    if not out.get("deleted"):
        return ToolResult(False, f"未删除（{out.get('reason')}）：{path}", out)
    return ToolResult(True, f"已删除 {out.get('kind')}：{path}", out)


async def _tool_web_search(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.web_search import web_search

    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult(False, "query 不能为空。", {"error": "empty_query"})
    backend_arg = (str(args.get("backend") or "auto").strip().lower()) or "auto"
    if backend_arg not in ("auto", "searxng", "ddg"):
        return ToolResult(False, f"backend 非法：{backend_arg}", {"error": "bad_backend"})
    try:
        max_results = max(1, min(int(args.get("max_results") or 8), 30))
    except (TypeError, ValueError):
        max_results = 8

    try:
        res = await web_search(query, max_results=max_results, backend=backend_arg)  # type: ignore[arg-type]
    except Exception as e:
        return ToolResult(False, f"web 搜索失败：{e}", {"error": str(e)})

    if not res.hits:
        msg = f"web 搜索未命中（backend={res.backend}）。"
        if res.error:
            msg += f" 错误：{res.error}"
        return ToolResult(False, msg, {"query": query, "backend": res.backend, "error": res.error, "hits": []})

    hits = [
        {"title": h.title, "url": h.url, "snippet": h.snippet[:300], "source": h.source}
        for h in res.hits
    ]
    note = f"（用 {res.backend}）"
    if res.error:
        note += f"；首选失败 fallback：{res.error}"
    return ToolResult(
        True,
        f"web 搜索「{query}」命中 {len(hits)} 条{note}。",
        {"query": query, "backend": res.backend, "hits": hits, "error": res.error},
    )


# ---------- delegate_subtask: spawn a child agent_loop ----------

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
    summary_head = (
        f"子 agent 完成（{len(tool_summaries)} 个工具调用）。"
        + (f" 错误：{last_error}" if last_error else "")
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


# ---------- run_python: sandboxed Python execution ----------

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
        head += f"\n--- 新增/修改文件 ---"
        for f in out["new_or_changed_files"][:10]:
            head += f"\n  {f['kind']} {f['path']} ({f['size']}B)"

    return ToolResult(bool(out["ok"]), head, out)


# ---------- Topic management tools ----------

async def _tool_list_topics(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import func as _func
    from app.models.topic import PaperTopic, Topic

    is_auto = args.get("is_auto")
    stmt = select(Topic).order_by(Topic.is_auto.asc(), Topic.name.asc())
    if isinstance(is_auto, bool):
        stmt = stmt.where(Topic.is_auto == is_auto)
    rs = await ctx.session.execute(stmt)
    topics = list(rs.scalars().all())
    items: list[dict[str, Any]] = []
    for t in topics:
        cnt_rs = await ctx.session.execute(
            select(_func.count(PaperTopic.paper_id)).where(PaperTopic.topic_id == t.id)
        )
        items.append(
            {
                "topic_id": t.id,
                "name": t.name,
                "slug": t.slug,
                "description": t.description or "",
                "is_auto": bool(t.is_auto),
                "paper_count": int(cnt_rs.scalar() or 0),
            }
        )
    note = "（库内还没有任何 topic，可考虑 create_topic 建几个或 auto_classify_paper 让 agent 自动建）" if not items else ""
    return ToolResult(True, f"共 {len(items)} 个主题。{note}", {"topics": items})


async def _tool_create_topic(ctx: AgentContext, args: dict) -> ToolResult:
    from app.api.topics import _color_or_default, _slugify
    from app.models.topic import Topic

    name = str(args.get("name") or "").strip()
    if not name:
        return ToolResult(False, "name 不能为空。", {"error": "empty_name"})
    if len(name) > 80:
        return ToolResult(False, "name 不超过 80 字符。", {"error": "name_too_long"})

    slug = _slugify(name)
    dup = await ctx.session.execute(
        select(Topic).where((Topic.name == name) | (Topic.slug == slug))
    )
    if dup.scalar_one_or_none() is not None:
        return ToolResult(False, f"同名或同 slug 的 topic 已存在：{name}", {"error": "duplicate"})

    t = Topic(
        id=str(uuid.uuid4()),
        name=name,
        slug=slug,
        description=str(args.get("description") or ""),
        color=_color_or_default(str(args.get("color") or "")),
        is_auto=bool(args.get("is_auto")),
    )
    ctx.session.add(t)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已创建 topic「{t.name}」（slug={t.slug}, is_auto={t.is_auto}）。",
        {"topic_id": t.id, "name": t.name, "slug": t.slug, "is_auto": t.is_auto},
    )


async def _tool_assign_paper_to_topic(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.topic import PaperTopic, Topic

    paper_id = str(args.get("paper_id") or "").strip()
    topic_id = str(args.get("topic_id") or "").strip()
    if not paper_id or not topic_id:
        return ToolResult(False, "缺少 paper_id 或 topic_id。", {"error": "missing_args"})

    paper = await ctx.session.get(Paper, paper_id)
    if paper is None:
        return ToolResult(False, f"文献不存在：{paper_id}", {"error": "no_paper"})
    topic = await ctx.session.get(Topic, topic_id)
    if topic is None:
        return ToolResult(False, f"topic 不存在：{topic_id}", {"error": "no_topic"})

    try:
        rel = max(0.0, min(1.0, float(args.get("relevance", 1.0))))
    except (TypeError, ValueError):
        rel = 1.0

    rs = await ctx.session.execute(
        select(PaperTopic).where(
            (PaperTopic.paper_id == paper_id) & (PaperTopic.topic_id == topic_id)
        )
    )
    existing = rs.scalar_one_or_none()
    if existing is None:
        ctx.session.add(
            PaperTopic(paper_id=paper_id, topic_id=topic_id, relevance=rel, source="user")
        )
    else:
        existing.relevance = max(existing.relevance, rel)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已把《{paper.title or paper_id}》归入主题「{topic.name}」（相关性 {rel:.2f}）。",
        {"paper_id": paper_id, "topic_id": topic_id, "relevance": rel},
    )


async def _tool_auto_classify_paper(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.topic_classifier import apply_classification, classify_paper

    paper_id = str(args.get("paper_id") or "").strip()
    if not paper_id:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    allow_new = bool(args.get("allow_new", True))

    paper = await ctx.session.get(Paper, paper_id)
    if paper is None:
        return ToolResult(False, f"文献不存在：{paper_id}", {"error": "no_paper"})

    cr = await classify_paper(ctx.session, paper_id, allow_new=allow_new)
    if cr is None:
        return ToolResult(False, "LLM 分类失败（详见日志）", {"error": "classifier_failed"})

    out = await apply_classification(
        ctx.session, paper_id, cr, auto_create_new=allow_new, source="auto"
    )
    if out.get("topic_id") is None:
        return ToolResult(
            False,
            f"没找到合适主题（allow_new={allow_new}）。理由：{cr.reason}",
            {"reason": cr.reason, "applied": False},
        )

    note = "（新建主题）" if out.get("created_new") else ""
    return ToolResult(
        True,
        f"已把《{paper.title or paper_id}》归入「{out['topic_name']}」{note}（置信 {out['relevance']:.2f}：{out['reason']}）。",
        out,
    )


async def _tool_delete_topic(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.topic import Topic

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除 topic 会清除所有论文与该主题的关联（论文不删）。请先用 list_topics 让用户确认。confirmed=true 才执行。",
            {"error": "confirmation_required"},
        )
    topic_id = str(args.get("topic_id") or "").strip()
    if not topic_id:
        return ToolResult(False, "缺少 topic_id。", {"error": "missing_topic_id"})
    topic = await ctx.session.get(Topic, topic_id)
    if topic is None:
        return ToolResult(False, f"topic 不存在：{topic_id}", {"error": "no_topic"})
    name = topic.name
    await ctx.session.delete(topic)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已删除主题「{name}」（关联自动清理）。",
        {"topic_id": topic_id, "name": name},
    )


async def _tool_cluster_and_label_topics(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.topic_clustering import (
        apply_clusters_as_topics,
        build_entity_index,
        compute_clusters,
        label_cluster,
    )

    try:
        min_shared = max(1, int(args.get("min_shared_entities") or 2))
    except (TypeError, ValueError):
        min_shared = 2
    try:
        min_jaccard = max(0.0, min(1.0, float(args.get("min_jaccard") or 0.0)))
    except (TypeError, ValueError):
        min_jaccard = 0.0
    try:
        min_size = max(1, int(args.get("min_cluster_size") or 1))
    except (TypeError, ValueError):
        min_size = 1
    confirmed = bool(args.get("confirmed"))

    idx = await build_entity_index(ctx.session)
    if not idx.paper_to_entities:
        return ToolResult(
            False,
            "库里还没有任何带图谱实体的论文。请先对相关论文跑 extract_knowledge_graph。",
            {"error": "no_graph_entities"},
        )

    clusters = compute_clusters(idx, min_shared_entities=min_shared, min_jaccard=min_jaccard)
    clusters = [c for c in clusters if len(c.paper_ids) >= min_size]

    preview = [
        {
            "size": len(c.paper_ids),
            "paper_ids": c.paper_ids[:5],  # 取头几条预览
            "sample_titles": [
                idx.paper_titles.get(pid, pid)[:60] for pid in c.paper_ids[:3]
            ],
            "top_entities": [
                idx.entity_names.get(eid, eid) for eid in c.shared_entities[:8]
            ],
        }
        for c in clusters
    ]
    total_clustered = sum(len(c.paper_ids) for c in clusters)

    if not confirmed:
        return ToolResult(
            True,
            f"[干跑] 共 {len(clusters)} 个簇，覆盖 {total_clustered} 篇论文。"
            f"传 confirmed=true 才会调 LLM 起名并落库（{len(clusters)} 次 LLM 调用）。",
            {
                "dry_run": True,
                "cluster_count": len(clusters),
                "total_clustered_papers": total_clustered,
                "clusters_preview": preview,
                "min_shared_entities": min_shared,
                "min_jaccard": min_jaccard,
            },
        )

    # confirmed：跑 LLM 命名 + 落库
    labels = []
    failed = 0
    for c in clusters:
        lbl = await label_cluster(c, idx)
        labels.append(lbl)
        if lbl is None:
            failed += 1

    out = await apply_clusters_as_topics(ctx.session, clusters, labels, source="cluster")

    summary = (
        f"完成：{len(out['topics'])} 个 topic 已创建/复用，"
        f"{out['assigned_paper_links']} 条 paper→topic 关联落库。"
        f"LLM 命名失败 {out['skipped_clusters_label_failed']} 簇。"
    )
    return ToolResult(
        True,
        summary,
        {
            "dry_run": False,
            "cluster_count": len(clusters),
            "label_failures": failed,
            **out,
        },
    )


async def _tool_find_papers_by_entities(ctx: AgentContext, args: dict) -> ToolResult:
    from app.rag.graph_retriever import find_candidate_papers
    from app.models.paper import Paper

    question = str(args.get("question") or ctx.user_message or "").strip()
    if not question:
        return ToolResult(False, "缺少 question。", {"error": "empty_question"})
    try:
        top_k = max(1, min(int(args.get("top_k") or 8), 30))
    except (TypeError, ValueError):
        top_k = 8

    candidates = await find_candidate_papers(ctx.session, question, top_k=top_k)
    if not candidates.votes:
        return ToolResult(
            True,
            f"从问题里抽到 {len(candidates.extracted_terms)} 个候选实体词："
            f"{candidates.extracted_terms}，但图谱里 0 匹配。"
            "可能这些实体的论文还没跑过 extract_knowledge_graph，或确实库内无相关",
            {
                "extracted_terms": candidates.extracted_terms,
                "matched_entities": candidates.matched_entities,
                "papers": [],
            },
        )

    pids = [v.paper_id for v in candidates.votes]
    rs = await ctx.session.execute(select(Paper).where(Paper.id.in_(pids)))
    title_map = {p.id: (p.title or p.id) for p in rs.scalars().all()}

    items = [
        {
            "paper_id": v.paper_id,
            "title": title_map.get(v.paper_id, v.paper_id),
            "vote_score": v.score,
            "matched_entities": v.matched_entities,
        }
        for v in candidates.votes
    ]
    head = (
        f"问题里抽到的实体词 {candidates.extracted_terms}；"
        f"匹配图谱实体 {candidates.matched_entities}；"
        f"投票出 {len(items)} 篇候选。"
    )
    return ToolResult(
        True,
        head + "\n" + "\n".join(
            f"  {i+1}. score={it['vote_score']:.2f} {it['title'][:60]} ← {it['matched_entities'][:3]}"
            for i, it in enumerate(items[:10])
        ),
        {
            "extracted_terms": candidates.extracted_terms,
            "matched_entities": candidates.matched_entities,
            "papers": items,
        },
    )


# ---------- wait_for_paper_pipeline：异步任务轮询直到终态 ----------

async def _tool_wait_for_paper_pipeline(ctx: AgentContext, args: dict) -> ToolResult:
    """轮询某篇论文的最新任务（下载/分析/预处理/向量化）直到稳定。

    "稳定" = 该篇没有任何 running/pending 任务，且 paper.status 不再处于 *ing 中间态
    （downloading/analyzing/preprocessing）。返回最近 N 条任务记录，含 error_message。
    """
    import asyncio as _asyncio
    from datetime import datetime as _dt, timezone as _tz

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    try:
        # 默认 60s（之前 30s 在多篇 + Akamai 兜底场景下经常不够）；最大 180s
        timeout = max(1, min(int(args.get("timeout_seconds") or 60), 180))
    except (TypeError, ValueError):
        timeout = 60
    try:
        interval = max(1, min(int(args.get("poll_interval_seconds") or 3), 30))
    except (TypeError, ValueError):
        interval = 3

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})

    INTERMEDIATE = {
        PaperStatus.downloading,
        PaperStatus.analyzing,
        PaperStatus.preprocessing,
    }

    deadline = _dt.now(_tz.utc).timestamp() + timeout
    last_status = paper.status
    polls = 0

    while True:
        await ctx.session.refresh(paper)
        last_status = paper.status

        rs = await ctx.session.execute(
            select(AgentTask)
            .where(AgentTask.related_paper_id == pid)
            .order_by(AgentTask.created_at.desc())
            .limit(8)
        )
        tasks = list(rs.scalars().all())
        running = [t for t in tasks if t.status in (TaskStatus.running, TaskStatus.pending)]

        stable = (paper.status not in INTERMEDIATE) and (not running)
        if stable or _dt.now(_tz.utc).timestamp() >= deadline:
            break
        polls += 1
        await _asyncio.sleep(interval)

    rs = await ctx.session.execute(
        select(AgentTask)
        .where(AgentTask.related_paper_id == pid)
        .order_by(AgentTask.created_at.desc())
        .limit(8)
    )
    tasks = list(rs.scalars().all())
    task_items = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "status": t.status.value,
            "error_message": t.error_message,
            "output_data": t.output_data if isinstance(t.output_data, dict) else None,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        }
        for t in tasks
    ]
    failed = [t for t in task_items if t["status"] == "failed"]

    intermediate_now = last_status in INTERMEDIATE
    running_now = [t for t in task_items if t["status"] in ("running", "pending")]

    # T4: 失败时给 agent 明确的下一步建议
    recommended_action: str | None = None
    next_tool: str | None = None

    if intermediate_now or running_now:
        summary = (
            f"《{paper.title or pid}》仍在流水线中：status={last_status.value}；"
            f"{len(running_now)} 个任务进行中。等了 {polls * interval}s 还在跑。"
            "下载/向量化未结束**不是失败**——再调一次 wait_for_paper_pipeline(timeout_seconds=120) 等下去。"
        )
        # 仍在跑 ≠ 失败：返回 ok=True 但用 recommended_action 通知 agent 继续等
        ok = True
        recommended_action = "wait_more"
        next_tool = "wait_for_paper_pipeline"
    elif failed:
        latest = failed[0]
        err = (latest.get("error_message") or "").lower()
        out_data = latest.get("output_data") or {}
        bot = bool(out_data.get("bot_challenge"))
        already_exists = "库内已存在" in (latest.get("error_message") or "")

        # 分类建议
        if already_exists:
            recommended_action = "skip_duplicate"
            next_tool = None
            suggestion = (
                "原因是库内已有同篇文献，直接告诉用户即可，无需重试。"
            )
        elif bot or "出版方返回 html" in err or "akamai" in err or "403" in err:
            # bot challenge / publisher 拦截 → 找 arXiv 替代
            recommended_action = "find_alternative"
            next_tool = "find_alternative_source"
            suggestion = (
                f"判定为出版方反爬拦截（bot_challenge=True 或 403/HTML 响应）。"
                f"立刻调用 find_alternative_source(paper_id={pid}) 找 arXiv preprint，"
                f"找到后用 replace_paper_url_and_retry 切换并重试。"
                f"若 arXiv 没收录，向用户解释并提供 article_url 让其手动下载。"
            )
        elif paper.arxiv_id:
            # arXiv 自己失败 → 罕见，可能 paper 被撤回 / id 错
            recommended_action = "report_to_user"
            next_tool = None
            suggestion = (
                "arXiv 直链失败（罕见情况）。可能 paper 被撤回或 arxiv_id 有误，"
                "建议告知用户、必要时核对 arxiv_id。"
            )
        elif paper.doi:
            # 非 bot 失败但有 DOI → 仍可试 arXiv 替代
            recommended_action = "find_alternative"
            next_tool = "find_alternative_source"
            suggestion = (
                f"下载失败但论文有 DOI。可尝试 find_alternative_source(paper_id={pid}) "
                f"看 arXiv 是否有 preprint 版本；找不到则告知用户失败原因。"
            )
        else:
            recommended_action = "report_to_user"
            next_tool = None
            suggestion = (
                "无 DOI / arxiv_id，且非 bot 拦截。可能是 URL 失效或网络问题，"
                "告知用户并附上原 article_url。"
            )

        article_url = out_data.get("article_url")
        summary = (
            f"《{paper.title or pid}》流水线**失败**：最后失败的任务是 {latest['task_type']}，"
            f"原因：{latest['error_message']}。当前 status={last_status.value}。\n"
            f"➜ 建议：{suggestion}"
            + (f" 原文章页：{article_url}" if article_url else "")
        )
        ok = False
    else:
        summary = (
            f"《{paper.title or pid}》流水线稳定。status={last_status.value}，"
            f"最近 {len(task_items)} 条任务均结束"
        )
        ok = last_status not in (PaperStatus.rejected,)

    return ToolResult(
        ok,
        summary,
        {
            "paper_id": pid,
            "title": paper.title,
            "current_status": last_status.value,
            "polls": polls,
            "waited_seconds": polls * interval,
            "timed_out": intermediate_now or bool(running_now),
            "tasks": task_items,
            "failed_tasks": failed,
            # T4: 明确告诉 agent 下一步该做什么
            "recommended_action": recommended_action,
            "next_tool": next_tool,
        },
    )


# ---------- 8 gap-fix tools ----------

async def _tool_get_current_time(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime as _dt, timezone as _tz

    now_utc = _dt.now(_tz.utc)
    return ToolResult(
        True,
        f"当前 UTC 时间：{now_utc.isoformat(timespec='seconds')}",
        {
            "utc_iso": now_utc.isoformat(),
            "utc_unix": now_utc.timestamp(),
            "weekday": now_utc.strftime("%A"),
            "date": now_utc.strftime("%Y-%m-%d"),
        },
    )


async def _tool_read_current_config(ctx: AgentContext, args: dict) -> ToolResult:
    from app.config import (
        embed_is_ready,
        get_settings,
        llm_is_ready,
        display_llm_api_base,
        display_embed_api_base,
    )

    s = get_settings()

    def _mask(v: str | None) -> str:
        if not v:
            return ""
        v = str(v)
        if len(v) <= 6:
            return "***"
        return v[:4] + "***" + v[-2:]

    cfg = {
        "app_env": s.APP_ENV,
        "llm": {
            "provider": s.LLM_PROVIDER,
            "model": s.LLM_MODEL,
            "connection_mode": s.LLM_CONNECTION_MODE,
            "base_url": s.LLM_BASE_URL or display_llm_api_base(s),
            "api_key_masked": _mask(s.LLM_API_KEY),
            "ready": llm_is_ready(s),
        },
        "embed": {
            "provider": s.EMBED_PROVIDER,
            "model": s.EMBED_MODEL,
            "connection_mode": s.EMBED_CONNECTION_MODE,
            "base_url": s.EMBED_BASE_URL or display_embed_api_base(s),
            "api_key_masked": _mask(s.EMBED_API_KEY),
            "ready": embed_is_ready(s),
        },
        "rerank": {
            "provider": s.RERANK_PROVIDER,
            "model": s.RERANK_MODEL,
            "base_url": s.RERANK_BASE_URL,
            "api_key_masked": _mask(s.RERANK_API_KEY),
            "rag_use_rerank": bool(s.RAG_USE_RERANK),
        },
        "rag": {
            "top_k": s.RAG_TOP_K,
            "use_rerank": bool(s.RAG_USE_RERANK),
        },
        "translation": {
            "provider": s.FREE_TRANSLATE_PROVIDER,
            "libretranslate_base_url": s.FREE_TRANSLATE_BASE_URL,
        },
        "qdrant": {
            "url": s.QDRANT_URL,
            "chunks_collection_base": s.QDRANT_COLLECTION,
            "memory_collection_base": s.QDRANT_MEMORY_COLLECTION,
        },
        "agent": {
            "max_steps": s.CHAT_AGENT_MAX_STEPS,
            "max_steps_deep": s.CHAT_AGENT_MAX_STEPS_DEEP,
            "use_skills": s.CHAT_USE_SKILLS,
            "skill_playbook": s.CHAT_SKILL_PLAYBOOK,
            "use_agent_loop": s.CHAT_USE_AGENT_LOOP,
            "search_relevance_gate": s.CHAT_SEARCH_RELEVANCE_GATE,
            "search_relevance_threshold": s.CHAT_SEARCH_RELEVANCE_THRESHOLD,
        },
        "web_search": {
            "provider": s.WEB_SEARCH_PROVIDER,
            "searxng_url_set": bool(s.SEARXNG_URL),
        },
    }
    summary = (
        f"LLM: {cfg['llm']['provider']}/{cfg['llm']['model']}"
        + ("（就绪）" if cfg['llm']['ready'] else "（未就绪）")
        + f" | Embed: {cfg['embed']['provider']}/{cfg['embed']['model']}"
        + ("（就绪）" if cfg['embed']['ready'] else "（未就绪）")
        + f" | Rerank: {cfg['rerank']['provider']}"
        + f" | RAG top_k={cfg['rag']['top_k']} rerank={'on' if cfg['rag']['use_rerank'] else 'off'}"
    )
    return ToolResult(True, summary, {"config": cfg})


async def _tool_update_memory(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.memory_store import _upsert_vector, _delete_vector
    from app.models.agent_memory import AgentMemory, MemoryKind

    mid = str(args.get("memory_id") or "").strip()
    if not mid:
        return ToolResult(False, "缺少 memory_id。", {"error": "missing_memory_id"})
    mem = await ctx.session.get(AgentMemory, mid)
    if mem is None:
        return ToolResult(False, f"记忆不存在：{mid}", {"error": "no_memory"})

    changed_content = False
    if "content" in args and args.get("content") is not None:
        c = str(args["content"]).strip()
        if not c:
            return ToolResult(False, "content 不能为空。", {"error": "empty_content"})
        if c != mem.content:
            mem.content = c
            changed_content = True

    if "kind" in args and args.get("kind") is not None:
        k = str(args["kind"]).strip().lower()
        try:
            mem.kind = MemoryKind(k)
        except ValueError:
            return ToolResult(False, f"未知 kind：{k}", {"error": "bad_kind"})

    if "tags" in args and args.get("tags") is not None:
        raw = args["tags"]
        if isinstance(raw, str):
            raw = [raw]
        mem.tags = [str(x).strip() for x in raw if str(x).strip()]

    if "pinned" in args and args.get("pinned") is not None:
        mem.pinned = bool(args["pinned"])

    if "confidence" in args and args.get("confidence") is not None:
        try:
            mem.confidence = max(0.0, min(1.0, float(args["confidence"])))
        except (TypeError, ValueError):
            pass

    await ctx.session.commit()

    # 内容改了 → 重做向量；保持 memory_id 不变，覆盖 Qdrant 点
    re_vectorized = False
    if changed_content:
        if mem.vector_id:
            try:
                await _delete_vector(mem.vector_id)
            except Exception:
                pass
        payload = {
            "memory_id": mem.id,
            "kind": mem.kind.value,
            "tags": list(mem.tags or []),
            "pinned": bool(mem.pinned),
            "confidence": float(mem.confidence or 0),
        }
        new_vid = await _upsert_vector(mem.id, mem.content, payload)
        if new_vid:
            mem.vector_id = new_vid
            re_vectorized = True
            await ctx.session.commit()

    return ToolResult(
        True,
        f"已更新记忆 {mid}"
        + ("（content 变了，已重做向量）" if re_vectorized else ""),
        {
            "memory_id": mid,
            "content_changed": changed_content,
            "re_vectorized": re_vectorized,
            "current": {
                "kind": mem.kind.value,
                "content": mem.content,
                "tags": list(mem.tags or []),
                "pinned": mem.pinned,
                "confidence": mem.confidence,
            },
        },
    )


async def _tool_update_paper_metadata(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime, timezone

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})

    changed: list[str] = []
    if "title" in args and args.get("title") is not None:
        new_t = str(args["title"]).strip()
        if new_t and new_t != paper.title:
            paper.title = new_t
            changed.append("title")
    if "abstract" in args and args.get("abstract") is not None:
        new_a = str(args["abstract"]).strip()
        if new_a != (paper.abstract or ""):
            paper.abstract = new_a
            changed.append("abstract")
    if "doi" in args and args.get("doi") is not None:
        new_d = str(args["doi"]).strip() or None
        if new_d != paper.doi:
            paper.doi = new_d
            changed.append("doi")
    if "arxiv_id" in args and args.get("arxiv_id") is not None:
        new_x = str(args["arxiv_id"]).strip() or None
        if new_x != paper.arxiv_id:
            paper.arxiv_id = new_x
            changed.append("arxiv_id")
    if "authors" in args and args.get("authors") is not None:
        raw = args["authors"]
        if isinstance(raw, list):
            authors_str = json.dumps(
                [str(x).strip() for x in raw if str(x).strip()],
                ensure_ascii=False,
            )
        else:
            authors_str = str(raw).strip()
        if authors_str != (paper.authors or ""):
            paper.authors = authors_str
            changed.append("authors")

    if not changed:
        return ToolResult(True, "没有需要更新的字段。", {"paper_id": pid, "changed": []})

    paper.updated_at = datetime.now(timezone.utc)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已更新《{paper.title or pid}》的字段：{', '.join(changed)}",
        {"paper_id": pid, "changed": changed},
    )


async def _tool_merge_graph_entities(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import or_ as _or, update as _update
    from app.models.graph import GraphEntity, GraphRelation

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "合并图谱实体不可恢复（源实体会被删）。请先告知用户具体合并方案，"
            "得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    raw_src = args.get("source_ids") or []
    if isinstance(raw_src, str):
        raw_src = [raw_src]
    source_ids = [str(x).strip() for x in raw_src if str(x).strip()]
    target_id = str(args.get("target_id") or "").strip()
    if not source_ids or not target_id:
        return ToolResult(False, "source_ids 与 target_id 都必填。", {"error": "missing_args"})
    if target_id in source_ids:
        return ToolResult(False, "target_id 不能在 source_ids 里。", {"error": "self_merge"})

    target = await ctx.session.get(GraphEntity, target_id)
    if target is None:
        return ToolResult(False, f"target 实体不存在：{target_id}", {"error": "no_target"})

    # 取并集 paper_ids
    def _paper_id_list(raw: Any) -> list[str]:
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(x) for x in raw if x]
        try:
            p = json.loads(str(raw))
            return [str(x) for x in p if x] if isinstance(p, list) else []
        except Exception:
            return []

    merged_pids: set[str] = set(_paper_id_list(target.paper_ids))
    merged_aliases: set[str] = set(_paper_id_list(target.aliases))
    deleted = []
    relations_redirected = 0
    for sid in source_ids:
        src = await ctx.session.get(GraphEntity, sid)
        if src is None:
            continue
        merged_pids.update(_paper_id_list(src.paper_ids))
        merged_aliases.update(_paper_id_list(src.aliases))
        # 加 source 的 name 作为 target 的 alias（保留原名供匹配）
        if src.name and src.name != target.name:
            merged_aliases.add(src.name)
        # 把指向 src 的关系全部 redirect 到 target
        rs = await ctx.session.execute(
            select(GraphRelation).where(
                _or(GraphRelation.source_id == sid, GraphRelation.target_id == sid)
            )
        )
        for rel in rs.scalars().all():
            if rel.source_id == sid:
                rel.source_id = target_id
            if rel.target_id == sid:
                rel.target_id = target_id
            relations_redirected += 1
        deleted.append({"entity_id": sid, "name": src.name})
        await ctx.session.delete(src)

    target.paper_ids = json.dumps(sorted(merged_pids), ensure_ascii=False)
    target.aliases = json.dumps(sorted(merged_aliases), ensure_ascii=False)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已合并 {len(deleted)} 个实体到「{target.name}」；迁移 {relations_redirected} 条关系；"
        f"合并后 paper_ids 共 {len(merged_pids)} 个、aliases {len(merged_aliases)} 个。",
        {
            "target_id": target_id,
            "target_name": target.name,
            "deleted_entities": deleted,
            "relations_redirected": relations_redirected,
            "paper_ids_count": len(merged_pids),
            "aliases_count": len(merged_aliases),
        },
    )


async def _tool_search_within_paper(ctx: AgentContext, args: dict) -> ToolResult:
    from app.rag.retriever import Retriever

    pid = str(args.get("paper_id") or "").strip()
    query = str(args.get("query") or "").strip()
    if not pid or not query:
        return ToolResult(False, "paper_id 和 query 都必填。", {"error": "missing_args"})
    try:
        top_k = max(1, min(int(args.get("top_k") or 6), 20))
    except (TypeError, ValueError):
        top_k = 6

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})
    if paper.status != PaperStatus.vectorized:
        return ToolResult(
            False,
            f"该论文还没向量化（当前 {paper.status.value}），无法做单篇片段检索；"
            "先 ingest_paper 走完流水线",
            {"error": "not_vectorized", "current_status": paper.status.value},
        )

    report = await Retriever().retrieve_report(
        query, top_k=top_k, filter_paper_ids=[pid]
    )
    chunks = report.chunks
    if not chunks:
        return ToolResult(
            True,
            f"在《{paper.title or pid}》中未检索到与「{query}」相关的片段（embed_ok={report.embed_ok}, search_ok={report.search_ok}）。",
            {"paper_id": pid, "query": query, "chunks": []},
        )

    items = [
        {
            "score": round(float(c.get("score") or 0), 3),
            "text": str(c.get("text") or "")[:600],
        }
        for c in chunks
    ]
    head = (
        f"在《{paper.title or pid}》中找到 {len(items)} 个相关片段：\n"
        + "\n".join(
            f"  {i+1}. ({it['score']}) {it['text'][:160]}…"
            for i, it in enumerate(items[:5])
        )
    )
    return ToolResult(
        True,
        head,
        {"paper_id": pid, "title": paper.title, "query": query, "chunks": items},
    )


async def _tool_find_similar_papers(ctx: AgentContext, args: dict) -> ToolResult:
    """读源论文所有片段向量求均值 → Qdrant 找最近邻 → 按 paper_id 聚合."""
    from qdrant_client import AsyncQdrantClient
    from qdrant_client.http import models as qm
    from app.config import get_settings as _gs
    from app.rag.collection_names import current_chunks_collection

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    try:
        top_k = max(1, min(int(args.get("top_k") or 5), 20))
    except (TypeError, ValueError):
        top_k = 5

    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"论文不存在：{pid}", {"error": "no_paper"})
    if paper.status != PaperStatus.vectorized:
        return ToolResult(
            False,
            f"该论文还没向量化（{paper.status.value}），无法找邻居。",
            {"error": "not_vectorized"},
        )

    settings = _gs()
    collection = current_chunks_collection()
    client = AsyncQdrantClient(url=settings.QDRANT_URL)
    try:
        # 拉源论文的所有片段向量
        offset = None
        vectors: list[list[float]] = []
        for _ in range(20):  # 最多 20 页
            scroll = await client.scroll(
                collection_name=collection,
                scroll_filter=qm.Filter(
                    must=[
                        qm.FieldCondition(
                            key="paper_id", match=qm.MatchValue(value=pid)
                        )
                    ]
                ),
                limit=64,
                offset=offset,
                with_payload=False,
                with_vectors=True,
            )
            pts, offset = scroll
            for pt in pts:
                if pt.vector and isinstance(pt.vector, list):
                    vectors.append(list(pt.vector))
            if offset is None:
                break

        if not vectors:
            return ToolResult(
                False,
                f"该论文在 Qdrant 里找不到任何片段（collection={collection}）。",
                {"error": "no_vectors_in_qdrant"},
            )

        dim = len(vectors[0])
        avg = [sum(v[i] for v in vectors) / len(vectors) for i in range(dim)]

        # 找最近邻，limit 给大一些（每篇可能多片段）
        resp = await client.query_points(
            collection_name=collection,
            query=avg,
            limit=top_k * 6,
        )
        hits = resp.points

        # 聚合到 paper_id：每篇取最高分 + 命中片段数
        by_paper: dict[str, dict[str, Any]] = {}
        for h in hits:
            pl = h.payload or {}
            opid = str(pl.get("paper_id") or "")
            if not opid or opid == pid:
                continue
            cur = by_paper.setdefault(opid, {"max_score": 0.0, "hits": 0})
            cur["max_score"] = max(cur["max_score"], float(h.score))
            cur["hits"] += 1

    finally:
        await client.close()

    if not by_paper:
        return ToolResult(
            True,
            f"《{paper.title or pid}》在库里没有相似论文（库内向量很少时常见）。",
            {"paper_id": pid, "similar": []},
        )

    # 按 max_score 降序
    ranked = sorted(by_paper.items(), key=lambda kv: -kv[1]["max_score"])[:top_k]
    # 拉标题
    target_ids = [opid for opid, _ in ranked]
    rs = await ctx.session.execute(select(Paper).where(Paper.id.in_(target_ids)))
    title_map = {p.id: (p.title or p.id) for p in rs.scalars().all()}

    items = [
        {
            "paper_id": opid,
            "title": title_map.get(opid, opid),
            "max_score": round(info["max_score"], 3),
            "matching_chunks": info["hits"],
        }
        for opid, info in ranked
    ]
    head = f"《{paper.title or pid}》最相似的 {len(items)} 篇：\n" + "\n".join(
        f"  {i+1}. ({it['max_score']:.2f}) {it['title'][:60]} ({it['matching_chunks']} 段命中)"
        for i, it in enumerate(items)
    )
    return ToolResult(True, head, {"paper_id": pid, "similar": items})


def _normalize_title_tokens(t: str) -> set[str]:
    """简单分词：小写、移非字母数字、去单字符和常见停用词。"""
    if not t:
        return set()
    s = re.sub(r"[^A-Za-z0-9]+", " ", t.lower())
    stop = {
        "a","an","the","of","and","or","in","on","for","to","with","by","from","at",
        "is","are","was","were","be","been","being","this","that","these","those",
        "we","i","our","you","they","he","she","it","its","as","but","not","no",
        "via","using","based","through","study","studies","analysis","review",
    }
    return {w for w in s.split() if len(w) > 2 and w not in stop}


def _title_similarity(a: str, b: str) -> float:
    """Jaccard token similarity 0~1。"""
    ta, tb = _normalize_title_tokens(a), _normalize_title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


async def _search_arxiv_for_alternative(
    title: str,
    first_authors: list[str],
    *,
    max_results: int = 8,
) -> list[dict[str, Any]]:
    """用标题 + 第一作者搜 arXiv，返回原始结果（含 arxiv_id / title / authors）。"""
    import httpx
    import xml.etree.ElementTree as ET
    from urllib.parse import quote as _q

    # 构造较精确的查询：title 全词 + au 限定 第一作者
    q_parts = []
    norm_title = re.sub(r"[^A-Za-z0-9 ]+", " ", title or "").strip()
    if norm_title:
        # arXiv api 用空格分词 + ti: 字段
        ti = " AND ".join(f"ti:{w}" for w in norm_title.split() if len(w) > 2)[:600]
        if ti:
            q_parts.append(f"({ti})")
    if first_authors:
        a = first_authors[0]
        last = a.split()[-1] if a else ""
        if last:
            q_parts.append(f"au:{last}")
    if not q_parts:
        return []
    q = " AND ".join(q_parts)
    url = (
        "http://export.arxiv.org/api/query"
        f"?search_query={_q(q)}&start=0&max_results={max_results}&sortBy=relevance"
    )

    out: list[dict[str, Any]] = []
    atom = "{http://www.w3.org/2005/Atom}"
    # arXiv 的 API 对高频请求会 429，要求约 3s/次。失败时退避重试一次
    root = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                r = await client.get(url)
                if r.status_code == 429:
                    await asyncio.sleep(4.0)
                    continue
                r.raise_for_status()
                root = ET.fromstring(r.text)
                break
        except Exception:
            if attempt == 0:
                await asyncio.sleep(2.0)
                continue
            return out
    if root is None:
        return out

    for entry in root.findall(f"{atom}entry"):
        te = entry.find(f"{atom}title")
        ie = entry.find(f"{atom}id")
        title_ = (te.text or "").strip().replace("\n", " ") if te is not None else ""
        raw_id = (ie.text or "").strip() if ie is not None else ""
        m = re.search(r"arxiv\.org/abs/([^/]+)", raw_id)
        arxiv_id = m.group(1) if m else raw_id.rsplit("/", 1)[-1]
        # 去掉版本号尾巴 vN
        clean_id = re.sub(r"v\d+$", "", arxiv_id) if arxiv_id else None
        authors_ = []
        for a in entry.findall(f"{atom}author"):
            ne = a.find(f"{atom}name")
            if ne is not None and ne.text:
                authors_.append(ne.text.strip())
        out.append(
            {
                "arxiv_id": clean_id,
                "title": title_,
                "authors": authors_,
            }
        )
    return out


async def _tool_find_alternative_source(ctx: AgentContext, args: dict) -> ToolResult:
    """给一个 paper_id，找它在 arXiv 上的可下载 preprint 版本。"""
    from app.models.paper import Paper as _Paper

    paper_id = str(args.get("paper_id") or "").strip()
    if not paper_id:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})

    paper = await ctx.session.get(_Paper, paper_id)
    if paper is None:
        return ToolResult(False, f"未找到 paper_id={paper_id}。", {"error": "not_found"})

    if paper.arxiv_id:
        return ToolResult(
            True,
            f"该论文本身已经是 arXiv 来源 (arxiv_id={paper.arxiv_id})，不需要找替代源。",
            {"already_arxiv": True, "arxiv_id": paper.arxiv_id},
        )

    title = (paper.title or "").strip()
    if not title:
        return ToolResult(
            False,
            "该 paper 没有标题，无法在 arXiv 搜索匹配。",
            {"error": "no_title"},
        )

    # authors 字段在 DB 里通常存 JSON 字符串或逗号串
    raw_authors = paper.authors or ""
    try:
        import json as _json

        parsed = _json.loads(raw_authors) if raw_authors.startswith("[") else None
    except Exception:
        parsed = None
    if isinstance(parsed, list):
        first_authors = [str(a) for a in parsed[:3]]
    else:
        first_authors = [s.strip() for s in str(raw_authors).split(",") if s.strip()][:3]

    results = await _search_arxiv_for_alternative(title, first_authors, max_results=8)
    if not results:
        return ToolResult(
            True,
            f"arXiv 没搜到与《{title[:60]}》匹配的 preprint。可能这篇没上 arXiv，建议告知用户手动下载。",
            {"found": False, "candidates": []},
        )

    # 计算相似度并排序
    scored: list[dict[str, Any]] = []
    for r in results:
        if not r.get("arxiv_id"):
            continue
        sim = _title_similarity(title, r.get("title") or "")
        scored.append({**r, "similarity": round(sim, 3)})
    scored.sort(key=lambda x: x["similarity"], reverse=True)

    best = scored[0] if scored else None
    if not best:
        return ToolResult(
            True,
            "arXiv 搜到结果但没有可用 arxiv_id。",
            {"found": False, "candidates": []},
        )

    THRESHOLD_STRONG = 0.6
    THRESHOLD_WEAK = 0.35
    if best["similarity"] >= THRESHOLD_STRONG:
        msg = (
            f"✓ 找到强匹配：《{best['title'][:80]}》arxiv_id={best['arxiv_id']} "
            f"相似度 {best['similarity']:.2f}。"
            f"可直接调 replace_paper_url_and_retry(paper_id={paper_id}, new_arxiv_id={best['arxiv_id']})。"
        )
        confidence = "strong"
    elif best["similarity"] >= THRESHOLD_WEAK:
        msg = (
            f"找到弱匹配：《{best['title'][:80]}》arxiv_id={best['arxiv_id']} "
            f"相似度 {best['similarity']:.2f}。"
            f"建议先跟用户确认是不是同一篇再 replace_paper_url_and_retry。"
        )
        confidence = "weak"
    else:
        msg = (
            f"没找到足够相似的 arXiv preprint（最高分 {best['similarity']:.2f}<{THRESHOLD_WEAK}）。"
            "建议提示用户手动下载。"
        )
        confidence = "none"

    return ToolResult(
        True,
        msg,
        {
            "paper_id": paper_id,
            "original_title": title,
            "best_match": best,
            "all_candidates": scored[:5],
            "confidence": confidence,
        },
    )


async def _tool_replace_paper_url_and_retry(ctx: AgentContext, args: dict) -> ToolResult:
    """把 paper 的 arxiv_id / url 换成新值，重置状态，重排下载。"""
    from app.api.tasks import _background_download, queue_download_task
    from app.models.paper import Paper as _Paper, PaperSource, PaperStatus

    paper_id = str(args.get("paper_id") or "").strip()
    new_arxiv_id = (args.get("new_arxiv_id") or "").strip() if args.get("new_arxiv_id") else None
    new_url = (args.get("new_url") or "").strip() if args.get("new_url") else None
    if not paper_id:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    if not new_arxiv_id and not new_url:
        return ToolResult(False, "需要 new_arxiv_id 或 new_url 至少一个。", {"error": "missing_target"})

    paper = await ctx.session.get(_Paper, paper_id)
    if paper is None:
        return ToolResult(False, f"未找到 paper_id={paper_id}。", {"error": "not_found"})

    if new_arxiv_id:
        # arxiv_id 形如 2401.04088 或 cs/0703109 —— 去掉可能的 .pdf / vN 尾巴
        aid = re.sub(r"\.pdf$", "", new_arxiv_id, flags=re.I)
        aid = re.sub(r"v\d+$", "", aid)
        paper.arxiv_id = aid
        paper.url = f"https://arxiv.org/abs/{aid}"
        paper.source = PaperSource.arxiv
    if new_url:
        paper.url = new_url
        # 不动 source；保持原来的来源

    paper.status = PaperStatus.found
    paper.local_path = None
    paper.error_message = None
    await ctx.session.commit()

    # 重新排队
    try:
        task_id = await queue_download_task(ctx.session, paper)
    except Exception as e:
        return ToolResult(
            False,
            f"重排下载失败：{e}",
            {"error": "queue_failed", "paper_id": paper_id},
        )
    # queue_download_task 只 add 不 commit，必须显式 commit 否则后台 session 看不到
    await ctx.session.commit()
    await enqueue_download(task_id)

    desc = []
    if new_arxiv_id:
        desc.append(f"arxiv_id→{paper.arxiv_id}")
    if new_url:
        desc.append(f"url→{paper.url[:60]}")
    return ToolResult(
        True,
        f"已把 paper_id={paper_id} 切换到 {' / '.join(desc)} 并重排下载 task_id={task_id}。"
        "**必须**用 wait_for_paper_pipeline 确认实际结果。",
        {"paper_id": paper_id, "task_id": task_id, "new_arxiv_id": paper.arxiv_id, "new_url": paper.url},
    )


async def _tool_import_paper_from_url(ctx: AgentContext, args: dict) -> ToolResult:
    """识别 arXiv / DOI 输入；查元数据；建 Paper 行；排队下载流水线。"""
    import re as _re
    import httpx
    import xml.etree.ElementTree as ET
    import uuid as _uuid
    from app.api.tasks import _background_download, queue_download_task
    from app.models.paper import PaperSource
    from app.rag.paper_identity import find_existing_paper

    raw_input = str(args.get("url_or_id") or "").strip()
    if not raw_input:
        return ToolResult(False, "缺少 url_or_id。", {"error": "missing_url_or_id"})

    # 1) 抽 arxiv_id
    arxiv_id: str | None = None
    doi: str | None = None
    m_abs = _re.search(r"arxiv\.org/abs/([0-9]{4}\.[0-9]{4,6}(?:v\d+)?|[a-z\-]+/\d+(?:v\d+)?)", raw_input, _re.I)
    m_pdf = _re.search(r"arxiv\.org/pdf/([0-9]{4}\.[0-9]{4,6}(?:v\d+)?|[a-z\-]+/\d+(?:v\d+)?)(?:\.pdf)?", raw_input, _re.I)
    m_id_only = _re.fullmatch(r"\s*([0-9]{4}\.[0-9]{4,6}(?:v\d+)?|[a-z\-]+/\d+(?:v\d+)?)\s*", raw_input, _re.I)
    if m_abs:
        arxiv_id = m_abs.group(1)
    elif m_pdf:
        arxiv_id = m_pdf.group(1)
    elif m_id_only:
        arxiv_id = m_id_only.group(1)

    # 2) DOI
    m_doi_url = _re.search(r"(?:doi\.org/|dx\.doi\.org/)(10\.[^\s]+)", raw_input, _re.I)
    m_doi_only = _re.fullmatch(r"\s*(10\.\S+/\S+)\s*", raw_input)
    if m_doi_url:
        doi = m_doi_url.group(1).rstrip("/")
    elif m_doi_only:
        doi = m_doi_only.group(1).rstrip("/")
    else:
        # Nature 文章 URL 的 article id 即 DOI 后半段，可拼回 10.1038/<article-id>
        m_nature = _re.search(r"nature\.com/articles/(s\d{5}-\d{3}-\d{5}-\d)", raw_input, _re.I)
        if m_nature:
            doi = f"10.1038/{m_nature.group(1)}"

    if not arxiv_id and not doi:
        return ToolResult(
            False,
            f"无法从「{raw_input[:80]}」识别 arxiv_id 或 DOI。"
            "支持：https://arxiv.org/abs/X、arxiv pdf 链接、纯 arxiv id、doi.org 链接、纯 doi。",
            {"error": "unrecognized_format"},
        )

    # 3) 查重
    existing = await find_existing_paper(
        ctx.session,
        {"doi": doi, "arxiv_id": arxiv_id, "title": None},
        exclude_paper_id=None,
    )
    if existing is not None:
        return ToolResult(
            True,
            f"该论文已在库内：《{existing.title or existing.id}》paper_id={existing.id} status={existing.status.value}",
            {
                "already_in_library": True,
                "paper_id": existing.id,
                "title": existing.title,
                "status": existing.status.value,
            },
        )

    # 4) 拉元数据
    title = ""
    abstract = ""
    authors: list[str] = []
    url_field = raw_input
    source_enum = PaperSource.arxiv if arxiv_id else PaperSource.manual

    if arxiv_id:
        try:
            atom = "{http://www.w3.org/2005/Atom}"
            api_url = f"http://export.arxiv.org/api/query?id_list={arxiv_id}"
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                r = await client.get(api_url)
                r.raise_for_status()
                root = ET.fromstring(r.text)
            entry = root.find(f"{atom}entry")
            if entry is None:
                raise RuntimeError("arxiv 未返回 entry")
            te = entry.find(f"{atom}title")
            se = entry.find(f"{atom}summary")
            title = (te.text or "").strip().replace("\n", " ") if te is not None else arxiv_id
            abstract = (se.text or "").strip().replace("\n", " ") if se is not None else ""
            for a in entry.findall(f"{atom}author"):
                ne = a.find(f"{atom}name")
                if ne is not None and ne.text:
                    authors.append(ne.text.strip())
            url_field = f"https://arxiv.org/abs/{arxiv_id}"
        except Exception as e:
            return ToolResult(
                False,
                f"arxiv 元数据拉取失败（id={arxiv_id}）：{e}",
                {"error": "arxiv_meta_failed", "arxiv_id": arxiv_id},
            )
    elif doi:
        try:
            async with httpx.AsyncClient(
                timeout=20.0,
                follow_redirects=True,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "studymate/1.0 (mailto:niklavs321@gmail.com)",
                },
            ) as client:
                r = await client.get(f"https://api.crossref.org/works/{doi}")
                r.raise_for_status()
                data = r.json()
            msg = data.get("message") or {}
            title = (msg.get("title") or [""])[0]
            abstract = msg.get("abstract") or ""
            # 去掉 jats 标签
            abstract = _re.sub(r"<[^>]+>", "", abstract).strip()
            for a in msg.get("author") or []:
                family = a.get("family") or ""
                given = a.get("given") or ""
                full = (given + " " + family).strip()
                if full:
                    authors.append(full)
            url_field = f"https://doi.org/{doi}"
        except Exception as e:
            return ToolResult(
                False,
                f"DOI 元数据拉取失败（{doi}）：{e}",
                {"error": "doi_meta_failed", "doi": doi},
            )

    if not title:
        title = arxiv_id or doi or raw_input

    paper = Paper(
        id=str(_uuid.uuid4()),
        title=title,
        authors=json.dumps(authors, ensure_ascii=False) if authors else None,
        abstract=abstract or None,
        doi=doi,
        arxiv_id=arxiv_id,
        url=url_field,
        source=source_enum,
        status=PaperStatus.found,
    )
    ctx.session.add(paper)
    await ctx.session.commit()
    await ctx.session.refresh(paper)

    # 排队下载
    try:
        task_id = await queue_download_task(ctx.session, paper)
        await ctx.session.commit()
        await enqueue_download(task_id)
    except Exception as e:
        return ToolResult(
            True,
            f"《{title[:60]}》已建条目（paper_id={paper.id}）但排队下载失败：{e}。"
            "可以稍后用 queue_paper_download 手动重试",
            {"paper_id": paper.id, "title": title, "download_queued": False, "error": str(e)},
        )

    return ToolResult(
        True,
        f"已新建《{title[:60]}》（paper_id={paper.id}）并排队下载，"
        f"用 wait_for_paper_pipeline 确认实际结果。",
        {
            "paper_id": paper.id,
            "title": title,
            "arxiv_id": arxiv_id,
            "doi": doi,
            "download_task_id": task_id,
            "authors_count": len(authors),
        },
    )


async def _tool_read_document(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.document import Document, DocumentCitation, DocumentSection
    from sqlalchemy import select as _sel

    doc_id = str(args.get("doc_id") or "").strip()
    if not doc_id:
        return ToolResult(False, "缺少 doc_id")
    doc = await ctx.session.get(Document, doc_id)
    if doc is None:
        return ToolResult(False, f"文档 {doc_id} 不存在")
    rs = await ctx.session.execute(
        _sel(DocumentSection)
        .where(DocumentSection.doc_id == doc_id)
        .order_by(DocumentSection.order_index.asc(), DocumentSection.created_at.asc())
    )
    sections = [
        {
            "id": s.id,
            "kind": s.kind,
            "title": s.title,
            "order_index": int(s.order_index or 0),
            "content": s.content or "",
        }
        for s in rs.scalars().all()
    ]
    rs2 = await ctx.session.execute(
        _sel(DocumentCitation)
        .where(DocumentCitation.doc_id == doc_id)
        .order_by(DocumentCitation.number.asc())
    )
    citations = [
        {"id": c.id, "paper_id": c.paper_id, "number": int(c.number)}
        for c in rs2.scalars().all()
    ]
    return ToolResult(
        True,
        f"已读取文档《{doc.title}》：{len(sections)} 节，{len(citations)} 条引用。",
        {
            "doc_id": doc.id,
            "title": doc.title,
            "workspace_id": doc.workspace_id,
            "sections": sections,
            "citations": citations,
        },
    )


async def _tool_update_document_section(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.document import Document, DocumentSection

    doc_id = str(args.get("doc_id") or "").strip()
    sec_id = str(args.get("section_id") or "").strip()
    content = args.get("content")
    if not doc_id or not sec_id:
        return ToolResult(False, "缺少 doc_id / section_id")
    if content is None:
        return ToolResult(False, "缺少 content")
    if not isinstance(content, str):
        content = str(content)
    if len(content) > 200_000:
        return ToolResult(False, "content 过长（>200KB），请分多次写或截短")
    sec = await ctx.session.get(DocumentSection, sec_id)
    if sec is None or sec.doc_id != doc_id:
        return ToolResult(False, "章节不存在")
    old_len = len(sec.content or "")
    sec.content = content
    await ctx.session.commit()
    doc = await ctx.session.get(Document, doc_id)
    return ToolResult(
        True,
        f"已覆盖文档《{doc.title if doc else doc_id}》的"
        f"「{sec.title or sec.kind}」章节（{old_len} → {len(content)} 字符）。",
        {"doc_id": doc_id, "section_id": sec_id, "old_length": old_len, "new_length": len(content)},
    )


async def _tool_append_document_section(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.document import Document, DocumentSection

    doc_id = str(args.get("doc_id") or "").strip()
    sec_id = str(args.get("section_id") or "").strip()
    text = args.get("text")
    if not doc_id or not sec_id:
        return ToolResult(False, "缺少 doc_id / section_id")
    if not text or not str(text).strip():
        return ToolResult(False, "text 为空")
    text = str(text)
    sec = await ctx.session.get(DocumentSection, sec_id)
    if sec is None or sec.doc_id != doc_id:
        return ToolResult(False, "章节不存在")
    existing = (sec.content or "").rstrip()
    sec.content = (existing + "\n\n" + text.strip()) if existing else text.strip()
    await ctx.session.commit()
    doc = await ctx.session.get(Document, doc_id)
    return ToolResult(
        True,
        f"已向《{doc.title if doc else doc_id}》的"
        f"「{sec.title or sec.kind}」章节追加 {len(text)} 字符。",
        {"doc_id": doc_id, "section_id": sec_id, "appended_chars": len(text)},
    )


async def _tool_add_document_citation(ctx: AgentContext, args: dict) -> ToolResult:
    import uuid as _uuid
    from app.models.document import Document, DocumentCitation
    from app.models.paper import Paper
    from sqlalchemy import select as _sel, func as _func

    doc_id = str(args.get("doc_id") or "").strip()
    paper_id = str(args.get("paper_id") or "").strip()
    if not doc_id or not paper_id:
        return ToolResult(False, "缺少 doc_id / paper_id")
    doc = await ctx.session.get(Document, doc_id)
    if doc is None:
        return ToolResult(False, "文档不存在")
    paper = await ctx.session.get(Paper, paper_id)
    if paper is None:
        return ToolResult(False, "paper 不存在")
    # 已有则复用
    rs = await ctx.session.execute(
        _sel(DocumentCitation).where(
            (DocumentCitation.doc_id == doc_id)
            & (DocumentCitation.paper_id == paper_id)
        )
    )
    existing = rs.scalar_one_or_none()
    if existing is not None:
        return ToolResult(
            True,
            f"《{paper.title or paper_id}》已是文档第 [{existing.number}] 条引用，复用即可。",
            {
                "doc_id": doc_id,
                "paper_id": paper_id,
                "number": int(existing.number),
                "reused": True,
                "marker": f"[{existing.number}]",
            },
        )
    max_num = await ctx.session.scalar(
        _sel(_func.max(DocumentCitation.number)).where(DocumentCitation.doc_id == doc_id)
    )
    number = int(max_num or 0) + 1
    cit = DocumentCitation(
        id=str(_uuid.uuid4()),
        doc_id=doc_id,
        paper_id=paper_id,
        number=number,
    )
    ctx.session.add(cit)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已把《{paper.title or paper_id}》加为第 [{number}] 条引用。"
        "现在可以 update_document_section / append_to_document_section 在正文里插 [{number}]。",
        {
            "doc_id": doc_id,
            "paper_id": paper_id,
            "number": number,
            "reused": False,
            "marker": f"[{number}]",
            "paper_title": paper.title,
        },
    )


# ----- 任务清单（TODO）管理：让 Allen 在多步任务中显式跟踪进度 -----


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
            return ToolResult(False, "items 必须是数组，收到字符串但 JSON 解析失败。", {"error": "bad_items_str"})
    if not isinstance(items_raw, list):
        return ToolResult(False, "items 必须是数组。", {"error": "bad_items_type"})
    if not items_raw:
        return ToolResult(
            False, "items 不能为空；如果想取消 plan，请提交全部 completed 的清单。",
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
        parsed_items.append(PlanItem(content=content, active_form=active, status=status))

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


# ----- Self-review：finish 前主动调用 reviewer 角色 LLM 自检 -----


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
            False, "draft_reply 不能为空；请把要发给用户的草稿完整传入。",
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
        logger.warning("[self_review] reviewer 输出非合法 JSON：%s ; raw=%r", e, raw[:300])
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
        summary = "self-review 通过（approve，无 issues）。可以直接 finish 把草稿发给用户。"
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


# ----- Skill 自助管理：仅 list + create_or_update；delete 留给用户在 /skills 操作 -----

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


async def _tool_create_or_update_skill(
    ctx: AgentContext, args: dict
) -> ToolResult:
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
            False, "缺少 description；请用一句话说明该 skill 做什么。",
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
        return ToolResult(False, "triggers 必须是字符串数组。", {"error": "bad_triggers"})
    triggers = [str(t).strip() for t in triggers_raw if str(t).strip()]

    patterns_raw = args.get("patterns") or []
    if not isinstance(patterns_raw, list):
        return ToolResult(False, "patterns 必须是字符串数组。", {"error": "bad_patterns"})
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


# ----- MCP 路由：把 mcp__<server>__<tool> 透传给对应 MCP server -----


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
        text[:300] + ("…" if len(text) > 300 else "")
        if text
        else f"({name} 无输出)"
    )
    return ToolResult(
        ok,
        summary if ok else f"MCP 工具失败：{summary}",
        {"text": text, "tool_name": name, "ok": ok},
    )
