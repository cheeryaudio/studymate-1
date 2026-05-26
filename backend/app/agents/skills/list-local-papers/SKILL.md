---
name: list-local-papers
description: 按主题列出本地库中相关文献（标题与摘要片段）
priority: 11
triggers: 列出文献,列出论文,有哪些论文,相关文献,本地列表,找一下库里的,库里的论文,检索本地
patterns: 列出.*论文|有哪些.*相关
playbook: [{"tool":"search_local_library","args":{"query":"$topic","limit":15}}]
finish_from: llm_once
---

# 列出本地相关文献

输出 `search_local_library` 结果中的标题列表；若用户要进一步解读某篇，可再分析或 RAG。
