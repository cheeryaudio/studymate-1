# 用图谱实体把全库论文聚类成 topic，最后 LLM 给每簇起名。
#
# 比起 auto_classify_paper 逐篇调 LLM（N 次），这里 N 篇论文 → K 个簇 → K 次 LLM 调用，
# 通常 K << N（典型 5-20 个簇）。前提：论文需先跑过 extract_knowledge_graph 拿到实体。
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.graph import GraphEntity
from app.models.paper import Paper
from app.models.topic import PaperTopic, Topic
from app.providers import get_llm_provider
from app.utils.logger import get_logger

logger = get_logger(__name__)


# ---------- 数据采集 ----------


@dataclass
class PaperEntityIndex:
    paper_to_entities: dict[str, set[str]]  # paper_id -> entity_id set
    entity_to_papers: dict[str, set[str]]  # entity_id -> paper_id set
    entity_names: dict[str, str]  # entity_id -> 显示名
    paper_titles: dict[str, str]  # paper_id -> 标题


def _safe_paper_id_list(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    try:
        parsed = json.loads(str(raw))
        return [str(x) for x in parsed if x] if isinstance(parsed, list) else []
    except Exception:
        return []


async def build_entity_index(session: AsyncSession) -> PaperEntityIndex:
    """读取 GraphEntity 表，建立 paper↔entity 双向索引（含标题缓存）。"""
    rs = await session.execute(select(GraphEntity))
    entities = list(rs.scalars().all())

    paper_to_entities: dict[str, set[str]] = {}
    entity_to_papers: dict[str, set[str]] = {}
    entity_names: dict[str, str] = {}
    all_paper_ids: set[str] = set()

    for e in entities:
        entity_names[e.id] = e.name or "(无名)"
        pids = set(_safe_paper_id_list(e.paper_ids))
        if not pids:
            continue
        entity_to_papers[e.id] = pids
        for pid in pids:
            paper_to_entities.setdefault(pid, set()).add(e.id)
            all_paper_ids.add(pid)

    # 拉 paper 标题（仅涉及到的）
    paper_titles: dict[str, str] = {}
    if all_paper_ids:
        rs_p = await session.execute(
            select(Paper.id, Paper.title).where(Paper.id.in_(list(all_paper_ids)))
        )
        for pid, title in rs_p.all():
            paper_titles[pid] = title or ""

    return PaperEntityIndex(
        paper_to_entities=paper_to_entities,
        entity_to_papers=entity_to_papers,
        entity_names=entity_names,
        paper_titles=paper_titles,
    )


# ---------- 聚类（基于共享实体的连通分量）----------


@dataclass
class Cluster:
    paper_ids: list[str]
    shared_entities: list[str]  # 簇内 top-N 高频实体 ids（按出现次数排序）


class _UnionFind:
    def __init__(self, items: list[str]) -> None:
        self.parent: dict[str, str] = {x: x for x in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb

    def groups(self) -> list[list[str]]:
        out: dict[str, list[str]] = {}
        for x in list(self.parent.keys()):
            out.setdefault(self.find(x), []).append(x)
        return list(out.values())


def compute_clusters(
    idx: PaperEntityIndex,
    *,
    min_shared_entities: int = 2,
    min_jaccard: float = 0.0,
) -> list[Cluster]:
    """按"共享实体数 >= min_shared_entities 或 Jaccard >= min_jaccard"连通成簇。"""
    papers = list(idx.paper_to_entities.keys())
    if not papers:
        return []

    # 共现计数：entity 把它的所有 paper 互相 +1
    pair_count: dict[tuple[str, str], int] = {}
    for _entity_id, paper_set in idx.entity_to_papers.items():
        ps = sorted(paper_set)
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                key = (ps[i], ps[j])
                pair_count[key] = pair_count.get(key, 0) + 1

    uf = _UnionFind(papers)
    for (a, b), shared in pair_count.items():
        if shared >= min_shared_entities:
            uf.union(a, b)
            continue
        if min_jaccard > 0.0:
            ea = idx.paper_to_entities.get(a, set())
            eb = idx.paper_to_entities.get(b, set())
            union_size = len(ea | eb)
            if union_size and shared / union_size >= min_jaccard:
                uf.union(a, b)

    groups = uf.groups()
    clusters: list[Cluster] = []
    for grp in groups:
        # 簇内 top 实体（按"被簇内多少篇论文持有"排序）
        ent_counter: dict[str, int] = {}
        for pid in grp:
            for eid in idx.paper_to_entities.get(pid, set()):
                ent_counter[eid] = ent_counter.get(eid, 0) + 1
        sorted_entities = sorted(ent_counter.items(), key=lambda kv: -kv[1])
        top_entities = [eid for eid, _cnt in sorted_entities[:12]]
        clusters.append(Cluster(paper_ids=grp, shared_entities=top_entities))

    # 大簇在前
    clusters.sort(key=lambda c: -len(c.paper_ids))
    return clusters


# ---------- LLM 命名 ----------


@dataclass
class ClusterLabel:
    name: str
    description: str


def _parse_json(text: str) -> dict[str, Any]:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.IGNORECASE)
        t = re.sub(r"\s*```$", "", t)
    return json.loads(t)


async def label_cluster(
    cluster: Cluster,
    idx: PaperEntityIndex,
) -> ClusterLabel | None:
    """用 LLM 给一个簇起主题名。失败返回 None。"""
    titles = [idx.paper_titles.get(pid, pid) for pid in cluster.paper_ids[:8]]
    entity_names = [
        idx.entity_names.get(eid, eid) for eid in cluster.shared_entities[:10]
    ]
    prompt = f"""下面这批论文共享一组实体；请给它们起一个主题（topic）名。

论文标题（前 8 篇）：
{chr(10).join(f"- {t}" for t in titles)}

簇内高频实体：
{", ".join(entity_names)}

任务：
1. 给这个 topic 起一个 4-12 字的中文名（避免太宽如"科学"或太窄如某个具体方法名）
2. 一句话描述（25 字以内）

只输出 JSON：
{{"name": "主题名", "description": "一句话描述"}}
"""
    try:
        llm = get_llm_provider()
        resp = await llm.chat([{"role": "user", "content": prompt}])
        data = _parse_json(resp)
    except Exception as e:
        logger.warning(
            "[topic_clustering] LLM 命名失败 cluster_size=%s: %s",
            len(cluster.paper_ids),
            e,
        )
        return None
    name = str(data.get("name") or "").strip()[:60]
    description = str(data.get("description") or "").strip()[:200]
    if not name:
        return None
    return ClusterLabel(name=name, description=description)


# ---------- 落库 ----------


async def apply_clusters_as_topics(
    session: AsyncSession,
    clusters: list[Cluster],
    labels: list[ClusterLabel | None],
    *,
    source: str = "cluster",
) -> dict[str, Any]:
    """按 cluster+label 建 topic（is_auto=true）并把论文 assign 进去。返回统计。"""
    from app.services.topics import color_or_default, slugify

    created_topics: list[dict[str, Any]] = []
    assigned_count = 0
    skipped_clusters = 0

    for cluster, label in zip(clusters, labels):
        if label is None:
            skipped_clusters += 1
            continue
        slug = slugify(label.name)
        # 同名 topic 存在则复用，否则新建
        rs = await session.execute(
            select(Topic).where((Topic.slug == slug) | (Topic.name == label.name))
        )
        existing = rs.scalar_one_or_none()
        if existing is not None:
            topic = existing
            created_new = False
        else:
            topic = Topic(
                id=str(uuid.uuid4()),
                name=label.name,
                slug=slug,
                description=label.description
                or f"按图谱实体共现自动聚类，{len(cluster.paper_ids)} 篇",
                color=color_or_default("6b7280"),
                is_auto=True,
            )
            session.add(topic)
            await session.flush()
            created_new = True

        # 关联论文：已存在则跳过（避免覆盖用户手动归类）
        rs_pt = await session.execute(
            select(PaperTopic.paper_id).where(
                (PaperTopic.topic_id == topic.id)
                & (PaperTopic.paper_id.in_(cluster.paper_ids))
            )
        )
        already = {row[0] for row in rs_pt.all()}
        for pid in cluster.paper_ids:
            if pid in already:
                continue
            session.add(
                PaperTopic(
                    paper_id=pid,
                    topic_id=topic.id,
                    relevance=0.8,  # 聚类置信度（不像单篇分析那么高）
                    source=source,
                )
            )
            assigned_count += 1

        created_topics.append(
            {
                "topic_id": topic.id,
                "name": topic.name,
                "slug": topic.slug,
                "created_new": created_new,
                "paper_count": len(cluster.paper_ids),
            }
        )

    await session.commit()
    return {
        "topics": created_topics,
        "assigned_paper_links": assigned_count,
        "skipped_clusters_label_failed": skipped_clusters,
    }
