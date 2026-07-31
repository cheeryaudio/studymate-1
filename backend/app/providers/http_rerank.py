# 通过 HTTPS POST {base}/rerank 调用 OpenAI 兼容或类 Cohere 的重排序 API。

from __future__ import annotations

from typing import Any

import httpx

from app.providers.base import BaseRerankProvider, ProviderError
from app.utils.retry import retry_async


def _parse_rerank_body(body: dict[str, Any]) -> list[tuple[int, float]]:
    """解析多种常见返回：Cohere 风格 results、OpenAI 风格 data、或直接列表。"""
    results = body.get("results")
    if isinstance(results, list) and results:
        out: list[tuple[int, float]] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            idx = item.get("index")
            if idx is None:
                continue
            score = item.get("relevance_score")
            if score is None:
                score = item.get("score") or item.get("relevance")
            if score is None:
                continue
            out.append((int(idx), float(score)))
        if out:
            return out

    data = body.get("data")
    if isinstance(data, list) and data:
        out2: list[tuple[int, float]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            idx = item.get("index")
            if idx is None:
                continue
            score = item.get("relevance_score") or item.get("score")
            if score is None:
                continue
            out2.append((int(idx), float(score)))
        if out2:
            return out2

    rankings = body.get("rankings")
    if isinstance(rankings, list) and rankings:
        out3: list[tuple[int, float]] = []
        for i, item in enumerate(rankings):
            if isinstance(item, dict):
                idx = item.get("index", i)
                score = (
                    item.get("relevance_score") or item.get("score") or 1.0 - i * 1e-6
                )
                out3.append((int(idx), float(score)))
            elif isinstance(item, int):
                out3.append((item, 1.0 - i * 1e-6))
        if out3:
            return out3

    raise ProviderError(f"无法解析 rerank 响应: keys={list(body.keys())[:12]}")


class HttpJsonRerankProvider(BaseRerankProvider):
    """POST {base_url}/rerank，JSON body: model, query, documents, top_n。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        b = (base_url or "").strip().rstrip("/")
        if not b:
            raise ValueError("HttpJsonRerankProvider 需要非空的 base_url")
        self._base = b
        self._api_key = (api_key or "").strip() or None
        self._model = (model or "").strip() or "rerank-2"
        self._extra = dict(extra_headers or {})

    async def rerank(
        self, query: str, documents: list[str], top_n: int
    ) -> list[tuple[int, float]]:
        if not documents:
            return []
        if top_n <= 0:
            return []
        # 空 query 时不浪费一次 HTTP 4xx，按原顺序给衰减分
        if not (query or "").strip():
            n0 = min(top_n, len(documents))
            return [(i, 1.0 - i * 1e-6) for i in range(n0)]
        n = min(top_n, len(documents))
        url = f"{self._base}/rerank"
        payload = {
            "model": self._model,
            "query": query,
            "documents": documents,
            "top_n": n,
        }
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            **self._extra,
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        async def _call():
            async with httpx.AsyncClient(timeout=60.0) as client:
                r = await client.post(url, json=payload, headers=headers)
                r.raise_for_status()
                return r.json()

        try:
            body = await retry_async(
                _call, attempts=2, base_delay=0.5, max_delay=4.0, label="rerank:http"
            )
        except httpx.HTTPError as e:
            raise ProviderError(f"Rerank HTTP 错误: {e}") from e
        except Exception as e:
            raise ProviderError(f"Rerank 请求失败: {e}") from e
        if not isinstance(body, dict):
            raise ProviderError("Rerank 响应不是 JSON 对象")
        pairs = _parse_rerank_body(body)
        pairs.sort(key=lambda x: -x[1])
        return pairs[:n]
