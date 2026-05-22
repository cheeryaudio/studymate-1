---
name: library-rag-only
description: 基于已向量化文献的语义问答（总结、解释、引用观点）
priority: 9
triggers: 根据库内,基于本地文献,库内论文,我们下载的论文,向量库,文献库回答,结合文献,据库内
patterns: 根据.*文献库|基于.*本地|结合.*文献
playbook: [{"tool":"query_library_rag","args":{"question":"$user_message"}}]
finish_from: last_tool
---

# 本地 RAG 问答

单步语义检索。用户若问「有没有某主题」优先走 check-local-library。
