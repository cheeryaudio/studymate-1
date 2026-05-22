---
name: task-status
description: 查看最近后台任务（下载、预处理、向量化、图谱等）
priority: 8
triggers: 任务进度,任务状态,后台任务,下载完了吗,执行状态,任务列表,排队情况,流水线进度
patterns: 任务.*进度|任务.*状态
playbook: [{"tool":"list_tasks","args":{"limit":15}}]
finish_from: last_tool
---

# 任务状态

`list_tasks` 后向用户说明各任务类型与是否完成，失败任务给出可重试建议。
