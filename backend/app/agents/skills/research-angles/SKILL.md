---
name: research-angles
description: 基于本地已向量化文献，给出研究方向与实验设计切入点
priority: 13
triggers: 研究方向,研究切入,实验设计,选题建议,创新点,可以做什么研究,研究建议,假设
patterns: 基于.*文献.*研究|设计.*实验
playbook: [{"tool":"suggest_research_angles","args":{"topic":"$topic"}}]
finish_from: last_tool
---

# 研究切入点

`topic` 取自用户问题主题。优先引用库内真实文献，勿编造未检索到的论文。
