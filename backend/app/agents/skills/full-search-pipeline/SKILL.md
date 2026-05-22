---
name: full-search-pipeline
description: 外网检索 + 自动下载/分析流水线（批量、耗时）
priority: 15
triggers: 一条龙,批量检索下载,检索并下载,下载并分析,自动流水线,全流程,搜一批
patterns: 检索.*下载.*分析|批量.*论文
playbook: [{"tool":"run_fulltext_search_pipeline","args":{"query":"$topic","max_results":5}}]
finish_from: last_tool
---

# 检索 + 流水线

`run_fulltext_search_pipeline` 会创建后台任务，回复中说明可在任务列表查看进度。
