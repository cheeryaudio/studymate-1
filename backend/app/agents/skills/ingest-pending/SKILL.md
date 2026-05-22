---
name: ingest-pending
description: 批量向量化：列出待处理文献并逐篇入库（多轮对话）
priority: 5
triggers: 批量向量化,全部向量化,向量化所有,还没向量化的,待向量化,预处理入库
---

# 批量向量化（引导）

1. `list_papers`，`status`=`downloaded`，`limit`=10，展示列表。
2. 询问用户要处理哪几篇；或用户说「全部」则对返回的每个 `paper_id` 依次 `ingest_paper`（每篇一步，勿编造 id）。
3. 完成后 `get_library_overview` 汇报向量化篇数。

单篇快速处理请用 **vectorize-next** 技能。
