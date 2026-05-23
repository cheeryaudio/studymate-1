# RAG 检索 Top-K 等运行参数（与 UI / Agent 共用）。
from __future__ import annotations

RAG_TOP_K_MIN = 1
RAG_TOP_K_MAX = 30


def clamp_rag_top_k(value: int | None = None) -> int:
    """解析并限制 Top-K；未传参时使用配置项 RAG_TOP_K。"""
    from app.config import get_settings

    s = get_settings()
    raw = int(s.RAG_TOP_K) if value is None else int(value)
    return max(RAG_TOP_K_MIN, min(RAG_TOP_K_MAX, raw))
