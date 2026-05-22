---
name: knowledge-graph
description: 从库内一篇相关文献抽取知识图谱（实体与关系）
priority: 9
triggers: 知识图谱,抽取图谱,实体关系,构建图谱,图谱抽取
patterns: 抽取.*图谱|构建.*图谱
playbook: [{"tool":"list_papers","args":{"keyword":"$topic","status":"vectorized","limit":1}},{"tool":"extract_knowledge_graph","args":{"paper_id":"$prev.papers[0].paper_id"}}]
finish_from: last_tool
---

# 单篇图谱

需文献已向量化。全库抽取请用 knowledge-graph-all。
