---
name: compare-library
description: 在本地库内对比多篇文献的方法、结论或差异
priority: 18
triggers: 对比,比较,区别,异同,vs,各自优劣,哪篇更好
patterns: 对比.*论文|比较.*文献
playbook: [{"tool":"search_local_library","args":{"query":"$topic","limit":15}},{"tool":"query_library_rag","args":{"question":"$user_message。请仅基于本地文献库检索结果，结构化对比（方法、数据、结论、局限），并注明对应论文标题。"}}]
finish_from: last_tool
---

# 库内对比

必须基于本地库；若检索结果不足，如实说明并建议导入或向量化相关 PDF。
