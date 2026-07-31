"""Allen 可用工具的 schema 清单。

从 agent_executor 拆出：原文件把 1300+ 行 JSON schema 和 83 个工具实现混在一处，
6600 行让「改一个工具的参数」必须在实现代码里翻页找。此处只放声明，不放实现。

注意 TOOL_SPECS 是**运行时可变**的同一个 list 对象：main.py 启动时会把 MCP server
暴露的工具 extend 进来（见 app/agents/mcp_client.py），所以别在别处重新构造它。
"""

from __future__ import annotations

import json
from typing import Any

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
                "url_or_id": {
                    "type": "string",
                    "description": "完整链接、arxiv_id 或 DOI",
                },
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
                "new_arxiv_id": {
                    "type": "string",
                    "description": "arXiv id，如 2401.04088（与 new_url 二选一）",
                },
                "new_url": {
                    "type": "string",
                    "description": "完整 PDF 直链（与 new_arxiv_id 二选一）",
                },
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
                "timeout_seconds": {
                    "type": "integer",
                    "description": "最长等候秒数 1-120，默认 30",
                },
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
                "paper_id": {
                    "type": "string",
                    "description": "单篇；与 all_vectorized 二选一",
                },
                "all_vectorized": {
                    "type": "boolean",
                    "description": "是否处理全部已向量化文献",
                },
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
            "properties": {
                "limit": {"type": "integer", "description": "最多返回数量，默认 30"}
            },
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
            "properties": {
                "limit": {"type": "integer", "description": "最多条数，默认 20"}
            },
        },
    },
    {
        "name": "get_graph_data",
        "description": "获取知识图谱节点/边数据；可按 paper_id、最小重要度、实体类型筛选",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {
                    "type": "string",
                    "description": "可选，只看某篇文献相关的子图",
                },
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
                "target_lang": {
                    "type": "string",
                    "description": "目标语言代码，如 zh/en，默认 zh",
                },
                "source_lang": {
                    "type": "string",
                    "description": "源语言代码，默认 auto",
                },
                "mode": {
                    "type": "string",
                    "description": "free | ai，默认 free（用配置的免费引擎）",
                },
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
                "api_key": {
                    "type": "string",
                    "description": "新 API Key；留空保留旧值",
                },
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
                "use_rerank": {
                    "type": "boolean",
                    "description": "true/false；不传则不改",
                },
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
                "provider": {
                    "type": "string",
                    "description": "google | bing | baidu | libretranslate",
                },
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
                "window_minutes": {
                    "type": "integer",
                    "description": "时间窗，分钟；默认 60，最大 1440",
                },
                "limit": {
                    "type": "integer",
                    "description": "每类返回上限，默认 20，最大 100",
                },
            },
        },
    },
    {
        "name": "get_agent_events",
        "description": "获取 agent 工具调用事件（含 tool_call/tool_result/confirmation_required），可按会话过滤",
        "parameters": {
            "type": "object",
            "properties": {
                "conversation_id": {
                    "type": "string",
                    "description": "可选，仅查某会话",
                },
                "limit": {"type": "integer", "description": "默认 20，最大 100"},
                "status": {
                    "type": "string",
                    "description": "可选过滤：success | failed | pending | info",
                },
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
                "limit": {
                    "type": "integer",
                    "description": "最多处理多少篇，默认 20，最大 200",
                },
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
                "timeout_seconds": {
                    "type": "integer",
                    "description": "CPU 时间上限，默认 10，最大 60",
                },
                "memory_mb": {
                    "type": "integer",
                    "description": "内存上限 MB，默认 512，最大 2048",
                },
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
                "max_steps": {
                    "type": "integer",
                    "description": "子 agent 工具调用上限，默认 12，最大 20",
                },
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
                "max_chars": {
                    "type": "integer",
                    "description": "返回正文字符上限；默认 20000",
                },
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
                "path": {
                    "type": "string",
                    "description": "可选，相对子目录；默认根目录",
                },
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
                "max_chars": {
                    "type": "integer",
                    "description": "返回字符上限，默认 50000",
                },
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
                "path": {
                    "type": "string",
                    "description": "相对路径（如 draft.md / notes/2026-05.md）",
                },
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
                "content": {
                    "type": "string",
                    "description": "新的章节正文（Markdown）",
                },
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
