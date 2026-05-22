---
name: knowledge-graph-all
description: 对全部已向量化文献批量抽取知识图谱（后台任务，较耗时）
priority: 6
triggers: 全库图谱,整个文献库图谱,全部图谱,批量抽取图谱
playbook: [{"tool":"extract_knowledge_graph","args":{"all_vectorized":true}}]
finish_from: last_tool
---

# 全库图谱

会创建后台任务；提醒用户可在任务列表与图谱页查看，勿重复提交。
