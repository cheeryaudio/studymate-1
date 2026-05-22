---
name: library-overview
description: 快速查看文献库篇数、向量化状态与最近文献列表
priority: 10
triggers: 文献库统计,库统计,有多少篇,几篇文献,库的状态,文献库状态,向量化了几篇
patterns: 多少.*篇|几.*篇|文献库.*统计
playbook: [{"tool":"get_library_overview","args":{}}]
finish_from: last_tool
---

# 库概览（轻量）

仅统计与最近标题，不做 RAG。若要归纳研究方向请用 summarize-library。
