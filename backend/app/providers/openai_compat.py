# 基于 OpenAI Python SDK 的兼容实现，覆盖 OpenAI / DeepSeek / Ollama 等 OpenAI 形态接口。

from typing import AsyncGenerator, List

import httpx
from openai import APIError, AsyncOpenAI, OpenAIError

from app.providers.base import BaseEmbedProvider, BaseLLMProvider, ProviderError


_DEFAULT_TIMEOUT = httpx.Timeout(120.0, connect=30.0)


class OpenAICompatLLMProvider(BaseLLMProvider):
    def __init__(self, base_url: str | None, api_key: str | None, model: str) -> None:
        self._model = model
        key = api_key or "ollama"
        self._client = AsyncOpenAI(
            base_url=base_url if base_url else None,
            api_key=key,
            timeout=_DEFAULT_TIMEOUT,
        )

    async def chat(self, messages: List[dict], **kwargs) -> str:
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                stream=False,
                **kwargs,
            )
            choice = resp.choices[0].message
            content = choice.content or ""
            return content
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"LLM chat 调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"LLM chat 未知错误: {e}") from e

    async def chat_stream(
        self, messages: List[dict], **kwargs
    ) -> AsyncGenerator[str, None]:
        try:
            stream = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                stream=True,
                **kwargs,
            )
            async for event in stream:
                delta = event.choices[0].delta
                if delta and delta.content:
                    yield delta.content
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"LLM 流式调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"LLM 流式未知错误: {e}") from e


class OpenAICompatEmbedProvider(BaseEmbedProvider):
    def __init__(self, base_url: str | None, api_key: str | None, model: str) -> None:
        self._model = model
        key = api_key or "ollama"
        self._client = AsyncOpenAI(
            base_url=base_url if base_url else None,
            api_key=key,
            timeout=_DEFAULT_TIMEOUT,
        )

    async def embed(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        try:
            resp = await self._client.embeddings.create(
                model=self._model,
                input=texts,
            )
            data = sorted(resp.data, key=lambda d: d.index)
            return [list(d.embedding) for d in data]
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"Embedding 调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"Embedding 未知错误: {e}") from e
