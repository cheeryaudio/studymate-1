# 基于 OpenAI Python SDK 的兼容实现，覆盖 OpenAI / DeepSeek / Ollama 等 OpenAI 形态接口。

import json
from typing import Any, AsyncGenerator, List

import httpx
from openai import APIError, AsyncOpenAI, OpenAIError

from app.providers.base import (
    BaseEmbedProvider,
    BaseLLMProvider,
    ChatWithToolsResult,
    ProviderError,
    ToolCall,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)


_DEFAULT_TIMEOUT = httpx.Timeout(120.0, connect=30.0)


def _log_cache_usage(usage: Any, *, model: str, stream: bool) -> None:
    """记录 prompt cache 命中比例，便于运维确认 caching 是否生效。

    各 provider 的字段位置：
      OpenAI / DeepSeek: usage.prompt_tokens_details.cached_tokens
      （Ollama 等本地不返回该字段，静默忽略）
    """
    if usage is None:
        return
    try:
        details = getattr(usage, "prompt_tokens_details", None)
        cached = getattr(details, "cached_tokens", 0) if details else 0
        prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
        if cached and prompt_tokens:
            ratio = cached / prompt_tokens
            logger.info(
                "[llm.cache] model=%s stream=%s prompt=%d cached=%d hit=%.1f%%",
                model,
                stream,
                prompt_tokens,
                cached,
                ratio * 100,
            )
        elif prompt_tokens >= 1024:
            # ≥1024 token 但 cached=0：可能 prefix 不稳定 / 冷启动 / provider 不支持
            logger.info(
                "[llm.cache] model=%s stream=%s prompt=%d cached=0 (miss)",
                model,
                stream,
                prompt_tokens,
            )
    except Exception:
        # 任何字段缺失都不影响主流程
        pass


class OpenAICompatLLMProvider(BaseLLMProvider):
    def __init__(self, base_url: str | None, api_key: str | None, model: str) -> None:
        self._model = model
        key = api_key or "ollama"
        # max_retries=4：OpenAI SDK 内置指数退避，覆盖 408 / 429 / 5xx 及网络中断
        self._client = AsyncOpenAI(
            base_url=base_url if base_url else None,
            api_key=key,
            timeout=_DEFAULT_TIMEOUT,
            max_retries=4,
        )

    async def chat(self, messages: List[dict], **kwargs) -> str:
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                stream=False,
                **kwargs,
            )
            _log_cache_usage(resp.usage, model=self._model, stream=False)
            choice = resp.choices[0].message
            content = choice.content or ""
            return content
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"LLM chat 调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"LLM chat 未知错误: {e}") from e

    async def chat_with_tools(
        self,
        messages: List[dict],
        *,
        tools: List[dict],
        parallel_tool_calls: bool = True,
        **kwargs,
    ) -> ChatWithToolsResult:
        """OpenAI / DeepSeek 等的原生 function calling 接口。

        - 入参 tools 是 OpenAI tools 格式：[{"type":"function","function":{...spec}}, ...]
        - 模型若调工具：finish_reason="tool_calls"，tool_calls 列表非空，content 通常为空
        - 模型若直接答：finish_reason="stop"，content 是最终答案
        """
        try:
            extra: dict[str, Any] = dict(kwargs)
            extra.setdefault("tool_choice", "auto")
            # DeepSeek 文档目前没有 parallel_tool_calls 字段；只对 OpenAI 显式有效。
            # 传过去 DeepSeek 会忽略未识别字段（OpenAI SDK 也不会校验 server-side schema），
            # 所以这里默认带上 parallel_tool_calls=True；不支持的 provider 自动 ignore。
            if parallel_tool_calls:
                extra["parallel_tool_calls"] = True
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                tools=tools,
                stream=False,
                **extra,
            )
            _log_cache_usage(resp.usage, model=self._model, stream=False)
            choice = resp.choices[0]
            msg = choice.message
            content = msg.content or ""
            finish_reason = (choice.finish_reason or "").strip()

            tool_calls: list[ToolCall] = []
            raw_calls = getattr(msg, "tool_calls", None) or []
            for tc in raw_calls:
                # 仅 function 类型；其它（如 future code interpreter）忽略
                if getattr(tc, "type", "function") != "function":
                    continue
                fn = getattr(tc, "function", None)
                if fn is None:
                    continue
                fn_name = (fn.name or "").strip()
                raw_args = fn.arguments or "{}"
                try:
                    parsed_args = json.loads(raw_args) if raw_args else {}
                    if not isinstance(parsed_args, dict):
                        parsed_args = {"_value": parsed_args}
                except json.JSONDecodeError:
                    # 模型偶发吐了非合法 JSON 的 arguments；记录后给空 dict，让 agent
                    # 层走错误处理而不是直接崩
                    logger.warning(
                        "[llm.tool_calls] %s.arguments not valid JSON: %r",
                        fn_name, raw_args[:200],
                    )
                    parsed_args = {}
                tool_calls.append(
                    ToolCall(id=tc.id or "", name=fn_name, arguments=parsed_args)
                )

            return ChatWithToolsResult(
                content=content,
                tool_calls=tool_calls,
                finish_reason=finish_reason,
            )
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"LLM tool 调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"LLM tool 未知错误: {e}") from e

    async def chat_stream(
        self, messages: List[dict], **kwargs
    ) -> AsyncGenerator[str, None]:
        try:
            # stream_options.include_usage 让流式 chunks 末尾追加一个含 usage 的 chunk
            # OpenAI / DeepSeek 都支持；Ollama 忽略此参数也无害
            extra = dict(kwargs)
            extra.setdefault("stream_options", {"include_usage": True})
            stream = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                stream=True,
                **extra,
            )
            async for event in stream:
                # 流末尾的 usage chunk 没有 choices，记录 cache 用量后跳过
                if not event.choices:
                    _log_cache_usage(getattr(event, "usage", None), model=self._model, stream=True)
                    continue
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
            max_retries=4,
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
