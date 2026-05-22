---
name: summarize-library
description: 深度盘点本地库：统计 + 摘要 + RAG 归纳研究方向
priority: 14
triggers: 总结文献库,盘点文献库,库里有什么,文献库概况,库里有啥,概括文献库,综述本地库,库内主题
patterns: 总结.*文献库|盘点.*库
playbook: [{"tool":"get_library_overview","args":{}},{"tool":"summarize_library","args":{"focus":"$topic"}},{"tool":"query_library_rag","args":{"question":"请根据文献库内容，分条列出主要研究方向、代表性论文标题及可继续深入的问题。"}}]
finish_from: last_tool
---

# 文献库深度盘点

与「库统计」不同：本技能含 RAG 归纳，适合写综述前的摸底。
