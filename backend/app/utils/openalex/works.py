# OpenAlex work 层：把原始 work JSON 归一成图节点，解析种子（含置信度），批量取工作。
from __future__ import annotations

import re
from difflib import SequenceMatcher

import httpx

from app.utils.logger import get_logger
from app.utils.openalex.client import (
    SELECT,
    clean_doi,
    get_json,
    short_id,
)

logger = get_logger(__name__)

# 标题相似度低于此值时认为"没找到"，而不是硬套一个错的种子。
# 老实现直接 per-page=1 取第一条，整张图可能画的是另一篇论文。
TITLE_MATCH_MIN = 0.62


def _norm_title(t: str | None) -> str:
    return re.sub(r"[^a-z0-9一-鿿]+", " ", (t or "").lower()).strip()


def title_similarity(a: str | None, b: str | None) -> float:
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def _authors(work: dict, n: int = 8) -> list[str]:
    names = [
        (a.get("author") or {}).get("display_name", "")
        for a in (work.get("authorships") or [])
    ]
    return [x for x in names if x][:n]


def _abstract(work: dict, limit: int = 700) -> str | None:
    """OpenAlex 给的是倒排索引（词 -> 位置列表），还原成正文。"""
    inv = work.get("abstract_inverted_index")
    if not isinstance(inv, dict) or not inv:
        return None
    slots: list[tuple[int, str]] = []
    for word, positions in inv.items():
        for pos in positions or []:
            slots.append((pos, word))
    if not slots:
        return None
    slots.sort(key=lambda x: x[0])
    text = " ".join(w for _, w in slots).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text or None


def _venue(work: dict) -> str | None:
    loc = work.get("primary_location") or {}
    src = loc.get("source") or {}
    return (src.get("display_name") or "").strip() or None


def _oa_url(work: dict) -> str | None:
    """能直接看全文的链接：优先 OA PDF，其次 OA 落地页。"""
    best = work.get("best_oa_location") or {}
    return best.get("pdf_url") or best.get("landing_page_url") or None


def node_from_work(work: dict, relation: str) -> dict:
    return {
        "openalex_id": short_id(work.get("id")),
        "title": (work.get("title") or "").strip() or "(无标题)",
        "year": work.get("publication_year"),
        "authors": _authors(work),
        "doi": clean_doi(work.get("doi")),
        "cited_by_count": int(work.get("cited_by_count") or 0),
        "relation": relation,
        "relations": [relation],
        "venue": _venue(work),
        "abstract": _abstract(work),
        "oa_url": _oa_url(work),
        "work_type": (work.get("type") or None),
        "ref_count": len(work.get("referenced_works") or []),
        "is_seed": relation == "seed",
    }


async def fetch_by_ids(client: httpx.AsyncClient, ids: list[str]) -> list[dict]:
    """按 OpenAlex ID 批量取（filter 一次最多 ~50 个 OR）。"""
    if not ids:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    short = []
    for x in ids:
        sid = short_id(x)
        if sid and sid not in seen:
            seen.add(sid)
            short.append(sid)
    for i in range(0, len(short), 50):
        batch = short[i : i + 50]
        data = await get_json(
            client,
            "/works",
            {
                "filter": "openalex_id:" + "|".join(batch),
                "per-page": 50,
                "select": SELECT,
            },
        )
        out.extend(data.get("results") or [])
    return out


async def fetch_citations(
    client: httpx.AsyncClient, work_id: str, limit: int
) -> list[dict]:
    """取引用了这篇的工作，按被引量降序（先看重要的）。"""
    if limit <= 0:
        return []
    data = await get_json(
        client,
        "/works",
        {
            "filter": f"cites:{work_id}",
            "per-page": min(limit, 50),
            "sort": "cited_by_count:desc",
            "select": SELECT,
        },
    )
    return data.get("results") or []


async def resolve_seed(
    client: httpx.AsyncClient,
    *,
    doi: str | None,
    title: str | None,
    openalex_id: str | None = None,
) -> dict:
    """把本地论文解析成 OpenAlex work。

    返回 {work, confidence, method, candidates}。method ∈ explicit|doi|title|none。
    标题回退会做相似度校验并把候选一并返回，让前端能让用户改选，
    而不是闷头画一张属于别的论文的图。
    """
    empty = {"work": None, "confidence": 0.0, "method": "none", "candidates": []}

    if openalex_id:
        works = await fetch_by_ids(client, [openalex_id])
        if works:
            return {
                "work": works[0],
                "confidence": 1.0,
                "method": "explicit",
                "candidates": [],
            }

    doi = clean_doi(doi)
    if doi:
        try:
            work = await get_json(client, f"/works/doi:{doi}", {"select": SELECT})
            if work and work.get("id"):
                return {
                    "work": work,
                    "confidence": 1.0,
                    "method": "doi",
                    "candidates": [],
                }
        except Exception as e:
            logger.info("[openalex] DOI 解析失败(%s)，回退标题搜索", e)

    if not (title or "").strip():
        return empty

    data = await get_json(
        client,
        "/works",
        {"search": title.strip(), "per-page": 5, "select": SELECT},
    )
    results = data.get("results") or []
    if not results:
        return empty

    scored = sorted(
        ((title_similarity(title, w.get("title")), w) for w in results),
        key=lambda x: x[0],
        reverse=True,
    )
    best_score, best = scored[0]
    candidates = [
        {
            "openalex_id": short_id(w.get("id")),
            "title": (w.get("title") or "").strip() or "(无标题)",
            "year": w.get("publication_year"),
            "authors": _authors(w, 4),
            "doi": clean_doi(w.get("doi")),
            "cited_by_count": int(w.get("cited_by_count") or 0),
            "score": round(s, 3),
        }
        for s, w in scored
    ]
    if best_score < TITLE_MATCH_MIN:
        logger.info(
            "[openalex] 标题匹配置信度过低 %.2f（本地: %s / 命中: %s）",
            best_score,
            (title or "")[:60],
            (best.get("title") or "")[:60],
        )
        # 仍然返回最佳候选，但把低置信度如实告诉前端
    return {
        "work": best,
        "confidence": round(best_score, 3),
        "method": "title",
        "candidates": candidates,
    }


__all__ = [
    "TITLE_MATCH_MIN",
    "fetch_by_ids",
    "fetch_citations",
    "node_from_work",
    "resolve_seed",
    "title_similarity",
]
