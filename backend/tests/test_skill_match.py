# 技能关键词匹配回归（不调用 LLM）。
from __future__ import annotations

import pytest

from app.agents.skill_loader import reload_skills_cache, resolve_skill

CASES: list[tuple[str, str]] = [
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
    ("向量化所有还没向量化的文献", "ingest-pending"),
    (
        "请排队下载 paper_id 550e8400-e29b-41d4-a716-446655440000",
        "queue-download",
    ),
    ("删除库里 transformer 相关论文", "delete-papers"),
    ("确认删除", "confirm-delete-papers"),
]


@pytest.fixture(autouse=True)
def _fresh_skill_cache() -> None:
    reload_skills_cache()


@pytest.mark.parametrize("query,expected_skill_id", CASES)
def test_resolve_skill_matches_expected(query: str, expected_skill_id: str) -> None:
    match = resolve_skill(query)
    assert match is not None, f"no skill for: {query!r}"
    assert (
        match.skill.skill_id == expected_skill_id
    ), f"query={query!r} expected={expected_skill_id} got={match.skill.skill_id}"
