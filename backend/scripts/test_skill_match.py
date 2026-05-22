from app.agents.skill_loader import resolve_skill, reload_skills_cache

reload_skills_cache()

CASES = [
    ("库里有没有 transformer 的论文", "check-local-library"),
    ("帮我搜 5 篇 reinforcement learning 论文下载", "external-search"),
    ("确认下载", "confirm-downloads"),
    ("文献库有多少篇", "library-overview"),
    ("总结文献库有哪些方向", "summarize-library"),
    ("对比库内 GAN 和 diffusion 的方法", "compare-library"),
    ("基于本地文献回答 attention 怎么做", "library-rag-only"),
    ("列出库里和 RL 相关的论文", "list-local-papers"),
    ("分析这篇 transformer 论文", "analyze-paper"),
    ("给我一些研究方向 关于多模态", "research-angles"),
    ("任务进度怎么样了", "task-status"),
    ("向量化下一篇", "vectorize-next"),
    ("检索并下载分析 3 篇 federated learning", "full-search-pipeline"),
    ("抽取知识图谱 关于 BERT", "knowledge-graph"),
    ("全库图谱", "knowledge-graph-all"),
]

ok = 0
for q, exp in CASES:
    m = resolve_skill(q)
    got = m.skill.skill_id if m else None
    if got == exp:
        ok += 1
        mark = "OK"
    else:
        mark = f"FAIL->{got}"
    print(mark, exp, "|", q[:50])

print(f"\n{ok}/{len(CASES)} passed")
