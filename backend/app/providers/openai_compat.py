# 基于 OpenAI Python SDK 的兼容实现，覆盖 OpenAI / DeepSeek / Ollama 等 OpenAI 形态接口。

import asyncio
import json
import re
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from openai import APIError, AsyncOpenAI, OpenAIError

from app.config import get_settings
from app.providers.base import (
    BaseEmbedProvider,
    BaseLLMProvider,
    ChatWithToolsResult,
    ProviderError,
    ToolCall,
)
from app.utils.logger import get_logger
from app.utils.retry import retry_async

logger = get_logger(__name__)


_DEFAULT_TIMEOUT = httpx.Timeout(120.0, connect=30.0)

# 兜底解析「文本格式工具调用」用的正则。部分模型（mimo / Qwen / Hermes 系）不走标准
# tool_calls 字段，而是把调用当文本塞进 content：
#   <tool_call><function=NAME><parameter=KEY>VALUE</parameter></function></tool_call>
# 标准解析拿不到 → 整段 XML 漏成正文、agent 误判“无工具可调”提前结束。
_TEXT_FUNC_RE = re.compile(r"<function=([^>\s]+)\s*>(.*?)</function>", re.DOTALL)
_TEXT_PARAM_RE = re.compile(r"<parameter=([^>\s]+)\s*>(.*?)</parameter>", re.DOTALL)
_TEXT_TOOLCALL_BLOCK_RE = re.compile(r"<tool_call>.*?</tool_call>", re.DOTALL)


def _parse_text_tool_calls(content: str) -> tuple[list["ToolCall"], str]:
    """从 content 里兜底解析文本格式工具调用，并把这些片段从 content 剥离。

    返回 (tool_calls, cleaned_content)。content 不含此类片段时原样返回。
    """
    if not content or "<function=" not in content:
        return [], content
    calls: list[ToolCall] = []
    for i, m in enumerate(_TEXT_FUNC_RE.finditer(content)):
        name = m.group(1).strip()
        body = m.group(2) or ""
        args: dict[str, Any] = {}
        for pm in _TEXT_PARAM_RE.finditer(body):
            key = pm.group(1).strip()
            raw = (pm.group(2) or "").strip()
            try:
                args[key] = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                args[key] = raw
        if name:
            calls.append(ToolCall(id=f"textcall_{i}", name=name, arguments=args))
    cleaned = _TEXT_TOOLCALL_BLOCK_RE.sub("", content)
    cleaned = _TEXT_FUNC_RE.sub("", cleaned)
    # 去掉残留的包裹方括号 / 空白
    cleaned = cleaned.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1].strip()
    return calls, cleaned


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

    async def chat(self, messages: list[dict], **kwargs) -> str:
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
        messages: list[dict],
        *,
        tools: list[dict],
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
                        fn_name,
                        raw_args[:200],
                    )
                    parsed_args = {}
                tool_calls.append(
                    ToolCall(id=tc.id or "", name=fn_name, arguments=parsed_args)
                )

            # 兜底：标准字段没拿到工具调用，但 content 里有文本格式的 <tool_call>，
            # 解析出来并从 content 剥离，避免整段 XML 漏成正文、agent 提前结束。
            if not tool_calls and content and "<function=" in content:
                text_calls, cleaned = _parse_text_tool_calls(content)
                if text_calls:
                    logger.warning(
                        "[llm.tool_calls] 从 content 兜底解析出 %d 个文本格式工具调用"
                        "（mimo/Qwen 非标准协议）：%s",
                        len(text_calls),
                        [c.name for c in text_calls],
                    )
                    tool_calls = text_calls
                    content = cleaned
                    if finish_reason in ("", "stop"):
                        finish_reason = "tool_calls"

            return ChatWithToolsResult(
                content=content,
                tool_calls=tool_calls,
                finish_reason=finish_reason,
            )
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"LLM tool 调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"LLM tool 未知错误: {e}") from e

    async def chat_with_tools_stream(
        self,
        messages: list[dict],
        *,
        tools: list[dict],
        parallel_tool_calls: bool = True,
        **kwargs,
    ) -> AsyncGenerator[tuple, None]:
        """流式版 chat_with_tools。逐增量 yield：
          ("reasoning", text) —— 推理型模型的思考增量（mimo reasoning_content / deepseek reasoning）
          ("content", text)   —— 正式回答增量
        末尾 yield ("final", ChatWithToolsResult)。

        典型路径：工具步 content 为空、只有 tool_calls；答案步 content 非空、无 tool_calls。
        非标准协议（mimo 偶发把 <function=…> 当文本塞 content）由末尾兜底解析处理。
        """
        try:
            extra: dict[str, Any] = dict(kwargs)
            extra.setdefault("tool_choice", "auto")
            if parallel_tool_calls:
                extra["parallel_tool_calls"] = True
            extra.setdefault("stream_options", {"include_usage": True})
            stream = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                tools=tools,
                stream=True,
                **extra,
            )
            content_parts: list[str] = []
            tool_acc: dict[int, dict] = {}  # index -> {id, name, args}
            finish_reason = ""
            async for event in stream:
                if not event.choices:
                    _log_cache_usage(
                        getattr(event, "usage", None), model=self._model, stream=True
                    )
                    continue
                choice = event.choices[0]
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
                delta = choice.delta
                if not delta:
                    continue
                rc = getattr(delta, "reasoning_content", None) or getattr(
                    delta, "reasoning", None
                )
                if rc:
                    yield ("reasoning", rc)
                if delta.content:
                    content_parts.append(delta.content)
                    yield ("content", delta.content)
                for tcd in getattr(delta, "tool_calls", None) or []:
                    idx = getattr(tcd, "index", 0) or 0
                    slot = tool_acc.setdefault(idx, {"id": "", "name": "", "args": ""})
                    if getattr(tcd, "id", None):
                        slot["id"] = tcd.id
                    fn = getattr(tcd, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            slot["name"] = fn.name
                        if getattr(fn, "arguments", None):
                            slot["args"] += fn.arguments

            content = "".join(content_parts)
            tool_calls: list[ToolCall] = []
            for idx in sorted(tool_acc):
                slot = tool_acc[idx]
                name = (slot["name"] or "").strip()
                if not name:
                    continue
                raw = slot["args"] or "{}"
                try:
                    parsed = json.loads(raw) if raw else {}
                    if not isinstance(parsed, dict):
                        parsed = {"_value": parsed}
                except json.JSONDecodeError:
                    logger.warning(
                        "[llm.tool_calls.stream] %s.arguments not valid JSON: %r",
                        name,
                        raw[:200],
                    )
                    parsed = {}
                tool_calls.append(
                    ToolCall(id=slot["id"] or "", name=name, arguments=parsed)
                )

            # mimo/Qwen 文本格式工具调用兜底（与非流式 chat_with_tools 一致）
            if not tool_calls and content and "<function=" in content:
                text_calls, cleaned = _parse_text_tool_calls(content)
                if text_calls:
                    tool_calls = text_calls
                    content = cleaned
                    if finish_reason in ("", "stop"):
                        finish_reason = "tool_calls"

            yield (
                "final",
                ChatWithToolsResult(
                    content=content, tool_calls=tool_calls, finish_reason=finish_reason
                ),
            )
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"LLM tool 流式调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"LLM tool 流式未知错误: {e}") from e

    async def chat_stream(
        self, messages: list[dict], **kwargs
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
                    _log_cache_usage(
                        getattr(event, "usage", None), model=self._model, stream=True
                    )
                    continue
                delta = event.choices[0].delta
                if delta and delta.content:
                    yield delta.content
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"LLM 流式调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"LLM 流式未知错误: {e}") from e


class OpenAICompatEmbedProvider(BaseEmbedProvider):
    def __init__(
        self,
        base_url: str | None,
        api_key: str | None,
        model: str,
        max_concurrency: int = 3,
    ) -> None:
        self._model = model
        key = api_key or "ollama"
        # max_retries=0：把重试交给 utils.retry.retry_async 统一管理（更长退避 +
        # 尊重 Retry-After + 可上报前端），避免 SDK 秒级退避与外层重试叠加成黑盒。
        self._client = AsyncOpenAI(
            base_url=base_url if base_url else None,
            api_key=key,
            timeout=_DEFAULT_TIMEOUT,
            max_retries=0,
        )
        # 全进程并发闸：批量向量化时多个后台任务会同时调 embed()，过高并发会被
        # 上游限流/拒绝。provider 是 lru_cache 单例，信号量挂在实例上即全局生效。
        # 延迟创建——asyncio.Semaphore 须绑定运行中的 event loop。
        self._max_concurrency = max(1, int(max_concurrency or 1))
        self._sem: asyncio.Semaphore | None = None

    def _get_sem(self) -> "asyncio.Semaphore":
        if self._sem is None:
            self._sem = asyncio.Semaphore(self._max_concurrency)
        return self._sem

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        settings = get_settings()

        async def _call():
            # 信号量在 _call 内获取，使退避 sleep 发生在锁外，不长时间占用并发额度。
            async with self._get_sem():
                return await self._client.embeddings.create(
                    model=self._model,
                    input=texts,
                )

        try:
            resp = await retry_async(
                _call,
                attempts=max(1, int(settings.EMBED_RETRY_ATTEMPTS)),
                base_delay=float(settings.EXTERNAL_RETRY_BASE_DELAY),
                max_delay=float(settings.EMBED_RETRY_MAX_DELAY),
                label="embed",
            )
            data = sorted(resp.data, key=lambda d: d.index)
            return [list(d.embedding) for d in data]
        except (APIError, OpenAIError) as e:
            raise ProviderError(f"Embedding 调用失败: {e}") from e
        except Exception as e:
            raise ProviderError(f"Embedding 未知错误: {e}") from e
