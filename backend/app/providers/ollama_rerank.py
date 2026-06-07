# Ollama /api/rerank 端点封装。

from __future__ import annotations

from typing import List, Tuple

import httpx

from app.providers.base import BaseRerankProvider, ProviderError
from app.utils.retry import retry_async


def normalize_ollama_host(base_url: str) -> str:
    """表单可能填 …/v1 或裸 host:port，统一为 Ollama 根（无尾部斜杠）。"""
    u = (base_url or "").strip().rstrip("/")
    if u.lower().endswith("/v1"):
        u = u[:-3].rstrip("/")
    if not u:
        u = "http://localhost:11434"
    return u


class OllamaRerankProvider(BaseRerankProvider):
    """POST {host}/api/rerank，body: model, query, documents, top_n。"""

    def __init__(self, base_url: str, model: str) -> None:
        self._host = normalize_ollama_host(base_url)
        self._model = (model or "").strip() or "llama3"
        if not self._model:
            raise ValueError("Ollama rerank 需要模型名")

    async def rerank(
        self, query: str, documents: List[str], top_n: int
    ) -> List[Tuple[int, float]]:
        if not documents:
            return []
        n = min(top_n, len(documents))
        url = f"{self._host}/api/rerank"
        payload = {
            "model": self._model,
            "query": query,
            "documents": documents,
            "top_n": n,
        }
        async def _call():
            async with httpx.AsyncClient(timeout=120.0) as client:
                r = await client.post(url, json=payload)
                r.raise_for_status()
                return r.json()

        try:
            body = await retry_async(_call, attempts=2, base_delay=0.5, max_delay=4.0, label="rerank:ollama")
        except httpx.HTTPError as e:
            raise ProviderError(f"Ollama Rerank HTTP 错误: {e}") from e
        except Exception as e:
            raise ProviderError(f"Ollama Rerank 失败: {e}") from e
        if not isinstance(body, dict):
            raise ProviderError("Ollama Rerank 响应不是 JSON 对象")
        raw_results = body.get("results") or []
        pairs: List[Tuple[int, float]] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            if "index" in item and item.get("relevance_score") is not None:
                pairs.append((int(item["index"]), float(item["relevance_score"])))
                continue
            doc_text = item.get("document")
            score = item.get("relevance_score")
            if doc_text is None or score is None:
                continue
            try:
                idx = documents.index(doc_text)
            except ValueError:
                continue
            pairs.append((idx, float(score)))
        if not pairs:
            raise ProviderError("Ollama Rerank 返回空结果或无法解析")
        pairs.sort(key=lambda x: -x[1])
        return pairs[:n]
