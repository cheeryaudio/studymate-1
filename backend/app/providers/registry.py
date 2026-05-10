# 根据全局配置实例化并缓存 LLM / Embed / Rerank 供应商单例。

from functools import lru_cache

from app.config import get_settings, resolve_embed_api_base, resolve_llm_api_base
from app.providers.base import BaseEmbedProvider, BaseLLMProvider, BaseRerankProvider
from app.providers.cohere_rerank import CohereRerankProvider
from app.providers.openai_compat import OpenAICompatEmbedProvider, OpenAICompatLLMProvider


class NoOpRerankProvider(BaseRerankProvider):
    """RERANK_PROVIDER=none 时使用：保持原顺序，分数为 0.0。"""

    async def rerank(
        self, query: str, documents: list[str], top_n: int
    ) -> list[tuple[int, float]]:
        n = min(top_n, len(documents))
        return [(i, 0.0) for i in range(n)]


class LocalPassthroughRerankProvider(BaseRerankProvider):
    """RERANK_PROVIDER=local 占位：按原文档顺序返回，后续可接本地模型。"""

    async def rerank(
        self, query: str, documents: list[str], top_n: int
    ) -> list[tuple[int, float]]:
        n = min(top_n, len(documents))
        return [(i, 1.0 - i * 1e-6) for i in range(n)]


@lru_cache
def get_llm_provider() -> BaseLLMProvider:
    s = get_settings()
    base = resolve_llm_api_base(s)
    return OpenAICompatLLMProvider(
        base_url=base,
        api_key=s.LLM_API_KEY,
        model=s.LLM_MODEL,
    )


@lru_cache
def get_embed_provider() -> BaseEmbedProvider:
    s = get_settings()
    base = resolve_embed_api_base(s)
    return OpenAICompatEmbedProvider(
        base_url=base,
        api_key=s.EMBED_API_KEY,
        model=s.EMBED_MODEL,
    )


@lru_cache
def get_rerank_provider() -> BaseRerankProvider:
    s = get_settings()
    if s.RERANK_PROVIDER == "none":
        return NoOpRerankProvider()
    if s.RERANK_PROVIDER == "local":
        return LocalPassthroughRerankProvider()
    if s.RERANK_PROVIDER == "cohere":
        key = s.RERANK_API_KEY
        if not key:
            raise ValueError("RERANK_PROVIDER=cohere 时必须设置 RERANK_API_KEY")
        return CohereRerankProvider(api_key=key, model=s.RERANK_MODEL or "rerank-multilingual-v3.0")
    raise ValueError(f"未知 RERANK_PROVIDER: {s.RERANK_PROVIDER}")


def clear_provider_caches() -> None:
    get_llm_provider.cache_clear()
    get_embed_provider.cache_clear()
    get_rerank_provider.cache_clear()
