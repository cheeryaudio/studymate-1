# 根据全局配置实例化并缓存 LLM / Embed / Rerank 供应商单例。

from functools import lru_cache

from app.config import get_settings, resolve_embed_api_base, resolve_llm_api_base
from app.providers.base import BaseEmbedProvider, BaseLLMProvider, BaseRerankProvider
from app.providers.cohere_rerank import CohereRerankProvider
from app.providers.http_rerank import HttpJsonRerankProvider
from app.providers.ollama_rerank import OllamaRerankProvider, normalize_ollama_host
from app.providers.openai_compat import (
    OpenAICompatEmbedProvider,
    OpenAICompatLLMProvider,
)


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
    # 优先用账户级激活预设（对话栏切换写入的「当前模型」）；未设置时回落 .env。
    # 缓存在 active_llm.set_active_llm() 切换时被清除，故此处可安全 lru_cache。
    from app.providers.active_llm import get_active_llm, resolve_active_base

    active = get_active_llm()
    if active:
        return OpenAICompatLLMProvider(
            base_url=resolve_active_base(active),
            api_key=active.get("api_key"),
            model=active.get("model"),
        )
    s = get_settings()
    base = resolve_llm_api_base(s)
    return OpenAICompatLLMProvider(
        base_url=base,
        api_key=s.LLM_API_KEY,
        model=s.LLM_MODEL,
    )


@lru_cache
def get_vision_capable_llm_provider() -> BaseLLMProvider | None:
    """返回一个能处理 vision content parts 的 LLM provider，给 agent_loop 在
    含用户附图的轮次使用。优先用 MULTIMODAL_VISION_MODEL（与多模态共用配置）；
    若用户未配多模态，返回 None 让 agent_loop 自行决定是否回退到主 LLM。

    返回的依然是 OpenAICompatLLMProvider 实例（含 chat_with_tools 能力），
    只是 base_url / api_key / model 换成 multimodal 配置。
    """
    s = get_settings()
    if (s.MULTIMODAL_PROVIDER or "").strip().lower() in ("", "none"):
        return None
    api_key = (s.MULTIMODAL_API_KEY or "").strip()
    base_url = (s.MULTIMODAL_BASE_URL or "").strip()
    if not api_key and not base_url:
        return None
    vision_model = (s.MULTIMODAL_VISION_MODEL or "gpt-4o-mini").strip()
    return OpenAICompatLLMProvider(
        base_url=base_url or None,
        api_key=api_key or None,
        model=vision_model,
    )


@lru_cache
def get_embed_provider() -> BaseEmbedProvider:
    s = get_settings()
    base = resolve_embed_api_base(s)
    return OpenAICompatEmbedProvider(
        base_url=base,
        api_key=s.EMBED_API_KEY,
        model=s.EMBED_MODEL,
        max_concurrency=getattr(s, "EMBED_MAX_CONCURRENCY", 3),
    )


def _rerank_api_key(s) -> str:
    return (s.RERANK_API_KEY or "").strip()


def _siliconflow_rerank_base(s) -> str:
    u = (s.RERANK_BASE_URL or "").strip().rstrip("/")
    return u or "https://api.siliconflow.cn/v1"


def _ollama_rerank_host(s) -> str:
    u = (s.RERANK_BASE_URL or "").strip()
    return (
        normalize_ollama_host(u)
        if u
        else normalize_ollama_host("http://localhost:11434")
    )


@lru_cache
def get_rerank_provider() -> BaseRerankProvider:
    s = get_settings()
    p = (s.RERANK_PROVIDER or "none").strip().lower()
    key = _rerank_api_key(s)
    model = (s.RERANK_MODEL or "").strip()

    if p == "none":
        return NoOpRerankProvider()
    if p == "local":
        return LocalPassthroughRerankProvider()
    if p == "cohere":
        if not key:
            raise ValueError("RERANK_PROVIDER=cohere 时必须设置 RERANK_API_KEY")
        return CohereRerankProvider(
            api_key=key, model=model or "rerank-multilingual-v3.0"
        )
    if p == "jina":
        if not key:
            raise ValueError("RERANK_PROVIDER=jina 时必须设置 RERANK_API_KEY")
        return HttpJsonRerankProvider(
            base_url="https://api.jina.ai/v1",
            api_key=key,
            model=model or "jina-reranker-v2-base-multilingual",
        )
    if p == "voyageai":
        if not key:
            raise ValueError("RERANK_PROVIDER=voyageai 时必须设置 RERANK_API_KEY")
        return HttpJsonRerankProvider(
            base_url="https://api.voyageai.com/v1",
            api_key=key,
            model=model or "rerank-2",
        )
    if p == "siliconflow":
        if not key:
            raise ValueError("RERANK_PROVIDER=siliconflow 时必须设置 RERANK_API_KEY")
        return HttpJsonRerankProvider(
            base_url=_siliconflow_rerank_base(s),
            api_key=key,
            model=model or "BAAI/bge-reranker-v2-m3",
        )
    if p == "ollama":
        return OllamaRerankProvider(
            base_url=_ollama_rerank_host(s),
            model=model or "llama3",
        )
    if p == "custom":
        base = (s.RERANK_BASE_URL or "").strip().rstrip("/")
        if not base:
            raise ValueError("RERANK_PROVIDER=custom 时必须设置 RERANK_BASE_URL")
        return HttpJsonRerankProvider(
            base_url=base,
            api_key=key or None,
            model=model or "rerank",
        )
    raise ValueError(f"未知 RERANK_PROVIDER: {s.RERANK_PROVIDER}")


def clear_provider_caches() -> None:
    get_llm_provider.cache_clear()
    get_embed_provider.cache_clear()
    get_rerank_provider.cache_clear()
