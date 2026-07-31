# 引文网络组装：解析种子 → 拉参考/被引/相似 → 算节点间相似度 → 出图。
# 支持多种子（前端双击节点"展开"时把它的 id 加进 extra_seed_ids 重新拉全图，
# 这样相似度是在合并后的全集上算的，比增量拼接更正确）。
from __future__ import annotations

import asyncio

import httpx

from app.utils.logger import get_logger
from app.utils.openalex.client import short_id
from app.utils.openalex.similarity import compute_similarity_edges
from app.utils.openalex.works import (
    fetch_by_ids,
    fetch_citations,
    node_from_work,
    resolve_seed,
)

logger = get_logger(__name__)

# relation 合并优先级（一个节点可能同时是 A 的参考、B 的被引）
_RELATION_RANK = {"seed": 0, "citation": 1, "reference": 2, "related": 3}

# 为了能按被引量挑"最重要的 N 篇参考文献"，得先多抓一些再排序裁剪
REF_POOL = 100


async def _seed_neighbourhood(
    client: httpx.AsyncClient,
    seed_work: dict,
    *,
    ref_limit: int,
    cite_limit: int,
    rel_limit: int,
) -> tuple[list[dict], list[dict], list[dict]]:
    seed_id = short_id(seed_work.get("id"))
    ref_ids = (seed_work.get("referenced_works") or [])[:REF_POOL]
    rel_ids = (seed_work.get("related_works") or [])[:rel_limit]

    refs, rels, cites = await asyncio.gather(
        fetch_by_ids(client, ref_ids),
        fetch_by_ids(client, rel_ids),
        fetch_citations(client, seed_id, cite_limit),
        return_exceptions=True,
    )
    if isinstance(refs, BaseException):
        logger.warning("[openalex] 参考文献拉取失败 %s: %s", seed_id, refs)
        refs = []
    if isinstance(rels, BaseException):
        rels = []
    if isinstance(cites, BaseException):
        logger.warning("[openalex] 被引拉取失败 %s: %s", seed_id, cites)
        cites = []

    # 老版本直接 referenced_works[:25] —— 那是 API 的任意顺序，不是重要性顺序。
    refs = sorted(refs, key=lambda w: int(w.get("cited_by_count") or 0), reverse=True)[
        :ref_limit
    ]
    return refs, cites, rels


async def build_citation_graph(
    *,
    doi: str | None = None,
    title: str | None = None,
    seed_openalex_id: str | None = None,
    extra_seed_ids: list[str] | None = None,
    ref_limit: int = 25,
    cite_limit: int = 25,
    rel_limit: int = 10,
    similarity_top_k: int = 4,
) -> dict | None:
    """返回 {seed, seed_id, seeds, nodes, edges, seed_confidence, ...}；解析不到种子返回 None。"""
    extra_seed_ids = [short_id(x) for x in (extra_seed_ids or []) if x]

    async with httpx.AsyncClient(timeout=30.0) as client:
        resolved = await resolve_seed(
            client, doi=doi, title=title, openalex_id=seed_openalex_id
        )
        primary = resolved["work"]
        if not primary:
            return None
        primary_id = short_id(primary.get("id"))

        extra_seed_ids = [x for x in dict.fromkeys(extra_seed_ids) if x != primary_id]
        extra_works = (
            await fetch_by_ids(client, extra_seed_ids) if extra_seed_ids else []
        )
        seed_works = [primary] + extra_works
        seed_ids = [short_id(w.get("id")) for w in seed_works]

        hoods = await asyncio.gather(
            *(
                _seed_neighbourhood(
                    client,
                    w,
                    ref_limit=ref_limit,
                    cite_limit=cite_limit,
                    rel_limit=rel_limit,
                )
                for w in seed_works
            )
        )

    # ---- 汇总节点 ----
    raw_works: dict[str, dict] = {}
    nodes: dict[str, dict] = {}
    direct: dict[tuple[str, str, str], dict] = {}

    def put(work: dict, relation: str) -> str | None:
        nid = short_id(work.get("id"))
        if not nid:
            return None
        raw_works.setdefault(nid, work)
        existing = nodes.get(nid)
        if existing is None:
            nodes[nid] = node_from_work(work, relation)
        else:
            if relation not in existing["relations"]:
                existing["relations"].append(relation)
            if _RELATION_RANK[relation] < _RELATION_RANK[existing["relation"]]:
                existing["relation"] = relation
            existing["is_seed"] = existing["is_seed"] or relation == "seed"
        return nid

    for w in seed_works:
        put(w, "seed")

    for seed_work, (refs, cites, rels) in zip(seed_works, hoods):
        sid = short_id(seed_work.get("id"))
        for w in refs:
            nid = put(w, "reference")
            if nid and nid != sid:
                direct[(sid, nid, "reference")] = {
                    "source": sid,
                    "target": nid,
                    "type": "reference",
                    "weight": 1.0,
                }
        for w in cites:
            nid = put(w, "citation")
            if nid and nid != sid:
                direct[(nid, sid, "citation")] = {
                    "source": nid,
                    "target": sid,
                    "type": "citation",
                    "weight": 1.0,
                }
        for w in rels:
            nid = put(w, "related")
            if nid and nid != sid:
                key = tuple(sorted((sid, nid))) + ("related",)
                direct.setdefault(
                    key,
                    {"source": sid, "target": nid, "type": "related", "weight": 0.4},
                )

    # ---- 节点间相似度边（本模块存在的意义）----
    ref_map = {
        nid: [short_id(r) for r in (raw_works[nid].get("referenced_works") or [])]
        for nid in nodes
    }
    sim_edges = compute_similarity_edges(ref_map, top_k=similarity_top_k)

    seed_node = nodes[primary_id]
    other_nodes = [n for nid, n in nodes.items() if nid != primary_id]

    return {
        "seed": seed_node,
        "seed_id": primary_id,
        "seed_ids": seed_ids,
        "seed_confidence": resolved["confidence"],
        "seed_resolved_by": resolved["method"],
        "seed_candidates": resolved["candidates"],
        "nodes": other_nodes,
        "edges": list(direct.values()) + sim_edges,
    }
