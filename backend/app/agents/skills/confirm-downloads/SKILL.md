---
name: confirm-downloads
description: 确认当前会话候选论文并开始下载
priority: 30
triggers: 确认下载,开始下载,下载选中的,就下载这些,下载吧,帮我下载,执行下载
patterns: 确认.*下载|下载.*选中
playbook: [{"tool":"confirm_pending_downloads","args":{}}]
finish_from: last_tool
---

# 确认下载

仅 `confirm_pending_downloads`，无需外网检索。
