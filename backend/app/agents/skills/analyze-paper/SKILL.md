---
name: analyze-paper
description: 对库内最相关的一篇文献做相关性/要点分析
priority: 12
triggers: 分析这篇,分析论文,精读,解读论文,相关性分析,这篇怎么样,要点总结
patterns: 分析.*论文|精读.*论文
playbook: [{"tool":"list_papers","args":{"keyword":"$topic","limit":1}},{"tool":"analyze_paper","args":{"paper_id":"$prev.papers[0].paper_id"}}]
finish_from: llm_once
---

# 分析单篇文献

先按 `$topic` 找最相关 1 篇再 `analyze_paper`。若列表为空，说明库内无匹配并建议外网检索或导入 PDF。

用户若提供 `paper_id`（UUID），可直接 `analyze_paper` 跳过列表（guide 模式由 Agent 处理）。
