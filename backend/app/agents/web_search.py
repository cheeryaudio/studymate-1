# Web search 两条后端通路：自托管 SearXNG（首选，不限速）+ DuckDuckGo（兜底，无依赖）。
# 上层只见一个 web_search() 入口，按 settings.WEB_SEARCH_PROVIDER 自动派发。
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.config import get_settings
from app.utils.logger import get_logger
from app.utils.retry import retry_async

logger = get_logger(__name__)


@dataclass(frozen=True)
class WebSearchHit:
    title: str
    url: str
    snippet: str
    source: str  # searxng | ddg


@dataclass(frozen=True)
class WebSearchResult:
    query: str
    backend: str
    hits: list[WebSearchHit]
    error: str | None = None


async def _search_searxng(query: str, max_results: int) -> list[WebSearchHit]:
    base = (get_settings().SEARXNG_URL or "").strip().rstrip("/")
    if not base:
        raise RuntimeError("SEARXNG_URL 未配置")
    params = {
        "q": query,
        "format": "json",
        "safesearch": "0",
        "language": "auto",
    }

    async def _call():
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(f"{base}/search", params=params)
            r.raise_for_status()
            return r.json()

    # 有 DDG 兜底，故只做一次短退避重试，避免拖慢；瞬时 5xx/限速时仍给一次机会。
    data = await retry_async(
        _call, attempts=2, base_delay=0.5, max_delay=4.0, label="searxng"
    )
    out: list[WebSearchHit] = []
    for item in (data.get("results") or [])[:max_results]:
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        snippet = str(item.get("content") or "").strip()
        if not url:
            continue
        out.append(
            WebSearchHit(title=title, url=url, snippet=snippet, source="searxng")
        )
    return out


async def _search_ddg(query: str, max_results: int) -> list[WebSearchHit]:
    # duckduckgo_search 是 sync 库；用 to_thread 包一下
    def _run() -> list[dict[str, Any]]:
        from duckduckgo_search import DDGS

        with DDGS() as ddgs:
            return list(ddgs.text(query, max_results=max_results, safesearch="off"))

    raw = await asyncio.to_thread(_run)
    out: list[WebSearchHit] = []
    for item in raw[:max_results]:
        title = str(item.get("title") or "").strip()
        url = str(item.get("href") or item.get("url") or "").strip()
        snippet = str(item.get("body") or "").strip()
        if not url:
            continue
        out.append(WebSearchHit(title=title, url=url, snippet=snippet, source="ddg"))
    return out


async def web_search(
    query: str,
    *,
    max_results: int = 8,
    backend: Literal["auto", "searxng", "ddg"] = "auto",
) -> WebSearchResult:
    """统一入口。auto 时先试 SearXNG（如配置），失败回退 DDG。"""
    query = (query or "").strip()
    if not query:
        return WebSearchResult(query="", backend="none", hits=[], error="empty query")
    max_results = max(1, min(int(max_results or 8), 30))

    settings = get_settings()
    resolved = backend
    if resolved == "auto":
        resolved = (
            settings.WEB_SEARCH_PROVIDER.strip().lower()
            if settings.WEB_SEARCH_PROVIDER
            else "auto"
        )
    if resolved == "auto":
        resolved = "searxng" if (settings.SEARXNG_URL or "").strip() else "ddg"

    primary_err: str | None = None
    if resolved == "searxng":
        try:
            hits = await _search_searxng(query, max_results)
            return WebSearchResult(query=query, backend="searxng", hits=hits)
        except Exception as e:
            primary_err = f"SearXNG 失败: {e}"
            logger.warning("[web_search] searxng failed, falling back to ddg: %s", e)

    # 走 DDG（无论是 fallback 还是直选）
    try:
        hits = await _search_ddg(query, max_results)
        return WebSearchResult(
            query=query,
            backend="ddg" + ("(fallback)" if primary_err else ""),
            hits=hits,
            error=primary_err,
        )
    except Exception as e:
        msg = f"DDG 也失败: {e}" if primary_err else f"DDG 检索失败: {e}"
        if primary_err:
            msg = f"{primary_err}；{msg}"
        return WebSearchResult(query=query, backend="error", hits=[], error=msg)
