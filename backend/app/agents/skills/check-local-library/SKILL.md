---
name: check-local-library
description: 本地库是否包含某主题 → 元数据检索 + RAG 作答
priority: 22
triggers: 库里有没有,本地有没有,我们库,库里有,文献库有没有,本地库有没有,库内有没有,有没有相关,是否存在,包含吗,有吗
patterns: 库.*有没有,有没有.*论文,本地.*有
playbook: [{"tool":"search_local_library","args":{"query":"$topic","limit":12}},{"tool":"query_library_rag","args":{"question":"$user_message"}}]
finish_from: last_tool
---

# 查本地库

先 `search_local_library` 再 `query_library_rag`。禁止改走外网或声称无法访问文献库。
