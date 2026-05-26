---
name: ingest-pending
description: 批量向量化：列出待处理文献并逐篇入库（多轮对话）
priority: 5
triggers: 批量向量化,全部向量化,向量化所有,还没向量化的,待向量化,预处理入库
playbook: [{"tool":"list_papers","args":{"status":"pending_vectorize","limit":10}},{"tool":"ingest_paper","args":{"paper_id":"$prev.papers[0].paper_id"}},{"tool":"get_library_overview","args":{}}]
finish_from: llm_once
---

# 批量向量化

playbook 会先列出 `pending_vectorize` 文献并向第一篇排队 `ingest_paper`，最后汇报库概况。

- 若列表为空，改查 `downloaded` 状态并提示用户先确认入库或分析。
- 用户说「全部」时，应对列表中每篇依次 `ingest_paper`（勿编造 id）。
- 单篇快速处理请用 **vectorize-next** 技能。
