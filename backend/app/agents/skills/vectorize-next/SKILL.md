---
name: vectorize-next
description: 将下一篇「已下载未向量化」文献送入预处理+向量化流水线
priority: 7
triggers: 向量化下一篇,入库下一篇,处理下一篇,向量化一篇,先向量化
patterns: 向量化.*一篇|向量化.*下一
playbook: [{"tool":"list_papers","args":{"status":"downloaded","limit":1}},{"tool":"ingest_paper","args":{"paper_id":"$prev.papers[0].paper_id"}}]
finish_from: llm_once
---

# 向量化下一篇

若 `list_papers` 无结果，提示用户先导入 PDF 或完成下载；批量可向量化请多次触发或说明篇数。
