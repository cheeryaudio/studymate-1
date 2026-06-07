# OpenAlex 客户端：拉某篇论文的引文网络（参考文献 / 被引 / 相似工作）。
# 用于 P1-3 引文图谱（ResearchRabbit / Connected Papers 式）。免费、无需 key；
# 带 mailto 走 polite pool 更稳。所有出网调用经 retry_async（label="openalex"）。
from __future__ import annotations

import httpx

from app.config import get_settings
from app.utils.logger import get_logger
from app.utils.retry import retry_async

logger = get_logger(__name__)

_BASE = "https://api.openalex.org"
# 只取需要的字段，省带宽
_SELECT = "id,title,publication_year,doi,cited_by_count,authorships,referenced_works,related_works"


def _params(extra: dict) -> dict:
    s = get_settings()
    p = dict(extra)
    mailto = getattr(s, "OPENALEX_MAILTO", "") or ""
    if mailto:
        p["mailto"] = mailto
    key = getattr(s, "OPENALEX_API_KEY", "") or ""
    if key:
        p["api_key"] = key
    return p


def _short_id(oa_id: str | None) -> str:
    return (oa_id or "").rsplit("/", 1)[-1]


def _clean_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip()
    for pre in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.lower().startswith(pre):
            d = d[len(pre):]
    return d or None


def _authors(work: dict, n: int = 5) -> list[str]:
    names = [
        (a.get("author") or {}).get("display_name", "")
        for a in (work.get("authorships") or [])
    ]
    return [x for x in names if x][:n]


def _node(work: dict, relation: str) -> dict:
    return {
        "openalex_id": _short_id(work.get("id")),
        "title": (work.get("title") or "").strip() or "(无标题)",
        "year": work.get("publication_year"),
        "authors": _authors(work),
        "doi": _clean_doi(work.get("doi")),
        "cited_by_count": int(work.get("cited_by_count") or 0),
        "relation": relation,
    }


async def _get(client: httpx.AsyncClient, path: str, params: dict) -> dict:
    async def _call() -> dict:
        r = await client.get(f"{_BASE}{path}", params=_params(params))
        r.raise_for_status()
        return r.json()

    return await retry_async(_call, attempts=3, label="openalex")


async def _resolve_work(
    client: httpx.AsyncClient, *, doi: str | None, title: str | None
) -> dict | None:
    """把本地论文解析成 OpenAlex work：优先 DOI 精确命中，回退标题搜索。"""
    doi = _clean_doi(doi)
    if doi:
        try:
            return await _get(client, f"/works/doi:{doi}", {"select": _SELECT})
        except Exception as e:  # noqa: BLE001
            logger.info("[openalex] DOI 解析失败(%s)，回退标题搜索", e)
    if title and title.strip():
        data = await _get(
            client, "/works",
            {"search": title.strip(), "per-page": 1, "select": _SELECT},
        )
        results = data.get("results") or []
        return results[0] if results else None
    return None


async def _fetch_by_ids(client: httpx.AsyncClient, ids: list[str]) -> list[dict]:
    if not ids:
        return []
    out: list[dict] = []
    short = [_short_id(x) for x in ids if x]
    for i in range(0, len(short), 50):  # OpenAlex filter 一次最多 ~50 个 OR
        batch = short[i:i + 50]
        data = await _get(
            client, "/works",
            {"filter": "openalex_id:" + "|".join(batch), "per-page": 50, "select": _SELECT},
        )
        out.extend(data.get("results") or [])
    return out


async def fetch_citation_graph(
    *,
    doi: str | None = None,
    title: str | None = None,
    ref_limit: int = 25,
    cite_limit: int = 25,
    rel_limit: int = 20,
) -> dict | None:
    """返回 {seed, seed_id, nodes[], edges[]}；解析不到种子返回 None。

    edges 方向以种子为中心：reference = 种子→被引文献；citation = 施引文献→种子；
    related = 种子↔相似工作（无向，用 source=种子表示）。
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        seed = await _resolve_work(client, doi=doi, title=title)
        if not seed:
            return None
        seed_id = _short_id(seed.get("id"))

        ref_ids = (seed.get("referenced_works") or [])[:ref_limit]
        rel_ids = (seed.get("related_works") or [])[:rel_limit]
        refs = await _fetch_by_ids(client, ref_ids)
        rels = await _fetch_by_ids(client, rel_ids)
        cites_data = await _get(
            client, "/works",
            {
                "filter": f"cites:{seed_id}",
                "per-page": cite_limit,
                "sort": "cited_by_count:desc",
                "select": _SELECT,
            },
        )
        cites = cites_data.get("results") or []

        nodes: dict[str, dict] = {}
        edges: list[dict] = []

        def add(work: dict, relation: str, direction: str) -> None:
            nid = _short_id(work.get("id"))
            if not nid or nid == seed_id:
                return
            if nid not in nodes:
                nodes[nid] = _node(work, relation)
            if direction == "in":
                edges.append({"source": nid, "target": seed_id, "type": relation})
            else:  # out / rel
                edges.append({"source": seed_id, "target": nid, "type": relation})

        for w in refs:
            add(w, "reference", "out")
        for w in cites:
            add(w, "citation", "in")
        for w in rels:
            add(w, "related", "rel")

        return {
            "seed": _node(seed, "seed"),
            "seed_id": seed_id,
            "nodes": list(nodes.values()),
            "edges": edges,
        }
