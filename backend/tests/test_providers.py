# 供应商层单元测试骨架：覆盖 noop rerank 与工厂函数行为。

import pytest

from app.providers.registry import (
    LocalPassthroughRerankProvider,
    NoOpRerankProvider,
    get_rerank_provider,
)


@pytest.mark.asyncio
async def test_noop_rerank_returns_prefix_indices() -> None:
    p = NoOpRerankProvider()
    out = await p.rerank("query", ["a", "b", "c"], top_n=2)
    assert out == [(0, 0.0), (1, 0.0)]


@pytest.mark.asyncio
async def test_local_passthrough_rerank() -> None:
    p = LocalPassthroughRerankProvider()
    out = await p.rerank("q", ["x", "y"], top_n=2)
    assert len(out) == 2
    assert out[0][0] == 0


def test_get_rerank_provider_cached_instance() -> None:
    get_rerank_provider.cache_clear()
    a = get_rerank_provider()
    b = get_rerank_provider()
    assert a is b
