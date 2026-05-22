---
name: queue-download
description: 为已知 paper_id 单独排队 PDF 下载
priority: 6
triggers: 排队下载,下载这篇,下载该文献,重新下载
patterns: [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}
playbook: [{"tool":"queue_paper_download","args":{"paper_id":"$paper_id"}}]
finish_from: last_tool
---

# 按 ID 下载

消息含 UUID 时 playbook 直接 `queue_paper_download`。

若无 id，先 `list_papers` 或 `search_local_library` 让用户确认要下载哪一篇，再 `queue_paper_download`。
