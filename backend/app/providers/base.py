# 定义 LLM、向量化、重排序三类供应商的抽象基类与统一异常类型。

from abc import ABC, abstractmethod
from typing import AsyncGenerator, List, Tuple


class ProviderError(Exception):
    """供应商调用失败时抛出，便于 API 层映射为 HTTP 错误。"""


class BaseLLMProvider(ABC):
    @abstractmethod
    async def chat(self, messages: List[dict], **kwargs) -> str:
        """非流式对话，返回完整文本。"""

    @abstractmethod
    async def chat_stream(
        self, messages: List[dict], **kwargs
    ) -> AsyncGenerator[str, None]:
        """流式对话，逐 token yield 文本片段。"""


class BaseEmbedProvider(ABC):
    @abstractmethod
    async def embed(self, texts: List[str]) -> List[List[float]]:
        """批量嵌入，顺序与输入一致。"""

    async def embed_one(self, text: str) -> List[float]:
        """单条文本嵌入。"""
        vectors = await self.embed([text])
        if not vectors:
            raise ProviderError("嵌入结果为空")
        return vectors[0]


class BaseRerankProvider(ABC):
    @abstractmethod
    async def rerank(
        self, query: str, documents: List[str], top_n: int
    ) -> List[Tuple[int, float]]:
        """返回 [(原始 index, score), ...]，按相关性降序。"""
