# 定义 LLM、向量化、重排序三类供应商的抽象基类与统一异常类型。

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """供应商调用失败时抛出，便于 API 层映射为 HTTP 错误。"""


@dataclass
class ToolCall:
    """LLM 通过 function calling 接口返回的工具调用请求。"""

    id: str  # provider 分配的 call id，回灌 tool message 时要原样带上
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChatWithToolsResult:
    """chat_with_tools 的统一返回值。"""

    content: str = ""  # 模型直接回复文本（无 tool_calls 时此字段是最终答案）
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""  # "stop" | "tool_calls" | "length" | ...


class BaseLLMProvider(ABC):
    @abstractmethod
    async def chat(self, messages: list[dict], **kwargs) -> str:
        """非流式对话，返回完整文本。"""

    @abstractmethod
    async def chat_stream(
        self, messages: list[dict], **kwargs
    ) -> AsyncGenerator[str, None]:
        """流式对话，逐 token yield 文本片段。"""

    async def chat_with_tools(
        self,
        messages: list[dict],
        *,
        tools: list[dict],
        parallel_tool_calls: bool = True,
        **kwargs,
    ) -> ChatWithToolsResult:
        """带原生 function calling 的非流式对话；默认实现抛 NotImplementedError。"""
        raise NotImplementedError(
            f"{self.__class__.__name__} 未实现 chat_with_tools；请使用旧 JSON-loop 路径"
        )


class BaseEmbedProvider(ABC):
    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        """批量嵌入，顺序与输入一致。"""

    async def embed_one(self, text: str) -> list[float]:
        """单条文本嵌入。"""
        vectors = await self.embed([text])
        if not vectors:
            raise ProviderError("嵌入结果为空")
        return vectors[0]


class BaseRerankProvider(ABC):
    @abstractmethod
    async def rerank(
        self, query: str, documents: list[str], top_n: int
    ) -> list[tuple[int, float]]:
        """返回 [(原始 index, score), ...]，按相关性降序。"""
