---
name: delete-papers
description: 查找待删除文献并请用户确认（不自动删除）
priority: 12
triggers: 删除文献,删除论文,从库里删,移除文献,清掉论文,去掉这些,删掉库里的
patterns: 删除.*论文|删除.*文献|移除.*文献
playbook: [{"tool":"search_local_library","args":{"query":"$topic","limit":15}}]
finish_from: template
finish_template: |
  已列出与「{topic}」相关的文献（见上方结果）。
  删除不可恢复（含 PDF 与向量）。请确认要删哪几篇：回复「确认删除」并说明标题或 paper_id，我再执行。
---

# 删除文献（确认前）

仅检索并列出目标，**不**自动调用 delete_paper/delete_papers。用户确认后由 Agent 调用删除工具且 `confirmed=true`。
