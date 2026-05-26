---
name: external-search
description: 外网检索新论文（arXiv/PubMed 等）→ 生成下载候选，待界面勾选
priority: 16
triggers: 外网搜,检索新论文,找新论文,网上搜,联网检索,找文献下载,搜论文下载,篇论文下载
patterns: 搜.*篇.*论文|找.*篇.*论文|download.*paper|search.*arxiv
playbook: [{"tool":"search_external_papers","args":{"query":"$topic","max_results":8}}]
finish_from: llm_once
finish_template: 已在 arXiv/PubMed 等来源检索「{topic}」，共 {count} 篇候选。请在下方列表勾选后回复「确认下载」。
---

# 外网检索

调用 `search_external_papers`。用户若提到「库里」则不应使用本技能。
