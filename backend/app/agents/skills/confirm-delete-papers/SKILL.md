---
name: confirm-delete-papers
description: 用户已确认后执行文献删除
priority: 31
triggers: 确认删除,确定删除,就删吧,删了吧,执行删除,同意删除
patterns: 确认.*删除|删除.*确认
playbook: []
finish_from: llm_once
---

# 确认删除

用户已确认删除意图。请根据上一轮列出的 paper_id 调用 `delete_paper` 或 `delete_papers`，且 **confirmed=true**。
若上下文缺少 paper_id，先 `list_papers` / `search_local_library` 再删。
