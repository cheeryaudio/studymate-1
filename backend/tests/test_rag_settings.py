# RAG Top-K 与配置项测试。
from app.rag.rag_settings import RAG_TOP_K_MAX, RAG_TOP_K_MIN, clamp_rag_top_k


def test_clamp_rag_top_k_default(monkeypatch) -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("RAG_TOP_K", "5")
    get_settings.cache_clear()
    assert clamp_rag_top_k() == 5
    get_settings.cache_clear()


def test_clamp_rag_top_k_override() -> None:
    assert clamp_rag_top_k(12) == 12
    assert clamp_rag_top_k(0) == RAG_TOP_K_MIN
    assert clamp_rag_top_k(99) == RAG_TOP_K_MAX
