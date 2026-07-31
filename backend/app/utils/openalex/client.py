# OpenAlex HTTP 层：鉴权参数、字段选择、短 ID / DOI 归一化、带重试的 GET。
# 免费、无需 key；带 mailto 走 polite pool 更稳。出网统一经 retry_async(label="openalex")。
from __future__ import annotations

import httpx

from app.config import get_settings
from app.utils.logger import get_logger
from app.utils.retry import retry_async

logger = get_logger(__name__)

BASE = "https://api.openalex.org"

# 只取需要的字段，省带宽。referenced_works 是相似度计算（文献耦合/共被引）的原料，
# 不是可选项 —— 少了它整张图就退化成没有节点间连线的星爆。
SELECT = ",".join(
    [
        "id",
        "title",
        "publication_year",
        "doi",
        "cited_by_count",
        "authorships",
        "referenced_works",
        "related_works",
        "primary_location",
        "best_oa_location",
        "abstract_inverted_index",
        "type",
    ]
)

# 解析种子时不需要摘要/位置，轻一点
SELECT_LIGHT = "id,title,publication_year,doi,cited_by_count,authorships"


def with_auth(extra: dict) -> dict:
    s = get_settings()
    p = dict(extra)
    mailto = getattr(s, "OPENALEX_MAILTO", "") or ""
    if mailto:
        p["mailto"] = mailto
    key = getattr(s, "OPENALEX_API_KEY", "") or ""
    if key:
        p["api_key"] = key
    return p


def short_id(oa_id: str | None) -> str:
    """https://openalex.org/W123 -> W123"""
    return (oa_id or "").rsplit("/", 1)[-1]


def clean_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip()
    for pre in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.lower().startswith(pre):
            d = d[len(pre) :]
    return d or None


async def get_json(client: httpx.AsyncClient, path: str, params: dict) -> dict:
    async def _call() -> dict:
        r = await client.get(f"{BASE}{path}", params=with_auth(params))
        r.raise_for_status()
        return r.json()

    return await retry_async(_call, attempts=3, label="openalex")
