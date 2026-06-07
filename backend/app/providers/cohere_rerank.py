# Cohere Rerank API 的异步封装，实现 BaseRerankProvider。

from typing import List, Tuple

import httpx

from app.providers.base import BaseRerankProvider, ProviderError
from app.utils.retry import retry_async


class CohereRerankProvider(BaseRerankProvider):
    """调用 Cohere v1/rerank 端点，需有效 API Key。"""

    _RERANK_URL = "https://api.cohere.ai/v1/rerank"

    def __init__(self, api_key: str, model: str = "rerank-english-v3.0") -> None:
        self._api_key = api_key
        self._model = model

    async def rerank(
        self, query: str, documents: List[str], top_n: int
    ) -> List[Tuple[int, float]]:
        if not documents:
            return []
        n = min(top_n, len(documents))
        payload = {
            "model": self._model,
            "query": query,
            "documents": documents,
            "top_n": n,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        async def _call():
            async with httpx.AsyncClient(timeout=60.0) as client:
                r = await client.post(self._RERANK_URL, json=payload, headers=headers)
                r.raise_for_status()
                return r.json()

        try:
            # rerank 在检索链路上对延迟敏感：只做一次短退避重试，避免瞬时抖动直接丢重排。
            body = await retry_async(_call, attempts=2, base_delay=0.5, max_delay=4.0, label="rerank:cohere")
        except httpx.HTTPError as e:
            raise ProviderError(f"Cohere Rerank HTTP 错误: {e}") from e
        except Exception as e:
            raise ProviderError(f"Cohere Rerank 未知错误: {e}") from e

        results = body.get("results") or []
        out: List[Tuple[int, float]] = []
        for item in results:
            idx = int(item["index"])
            score = float(item["relevance_score"])
            out.append((idx, score))
        return out
