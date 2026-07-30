# 派生 Qdrant 集合名：按 (provider, model) 隔离，避免切换 embed 时跨向量空间污染。
#
# 规则：
#   chunks_collection_for(provider, model) -> "{QDRANT_COLLECTION}_{provider}_{model_slug}"
#   memory_collection_for(provider, model) -> "{QDRANT_MEMORY_COLLECTION}_{provider}_{model_slug}"
# 当 provider 或 model 未配置时，回退到 raw 设置值（兼容旧集合名 / 第一次启动空配置）。
from __future__ import annotations

import re
from typing import Optional

from app.config import get_settings

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slug(text: str) -> str:
    s = _SLUG_RE.sub("-", (text or "").strip().lower()).strip("-")
    return s[:80]  # Qdrant 集合名整体保守限制


def _suffix(provider: Optional[str], model: Optional[str]) -> str:
    p = (provider or "").strip()
    m = (model or "").strip()
    if not p or not m:
        return ""
    return f"_{_slug(p)}_{_slug(m)}"


def chunks_collection_for(
    provider: Optional[str],
    model: Optional[str],
    *,
    contextual: bool | None = None,
    base: str | None = None,
) -> str:
    """显式按 (provider, model) 构造文献片段集合名；空配置退回设置默认。

    ``contextual`` / ``base`` 可显式传入，供长任务在启动时冻结配置快照，避免任务
    执行期间切换 embedding 设置后把旧模型向量写入新集合。未传时保持原有行为。
    """
    s = get_settings() if base is None or contextual is None else None
    collection_base = base if base is not None else s.QDRANT_COLLECTION
    use_contextual = (
        bool(contextual)
        if contextual is not None
        else bool(getattr(s, "RAG_CONTEXTUAL_CHUNKS", False))
    )
    suffix = _suffix(provider, model)
    name = f"{collection_base}{suffix}" if suffix else collection_base
    if use_contextual:
        name = f"{name}_ctx"
    return name


def memory_collection_for(provider: Optional[str], model: Optional[str]) -> str:
    """同上，长期记忆集合名。"""
    base = get_settings().QDRANT_MEMORY_COLLECTION
    suffix = _suffix(provider, model)
    return f"{base}{suffix}" if suffix else base


def current_chunks_collection() -> str:
    s = get_settings()
    return chunks_collection_for(s.EMBED_PROVIDER, s.EMBED_MODEL)


def current_memory_collection() -> str:
    s = get_settings()
    return memory_collection_for(s.EMBED_PROVIDER, s.EMBED_MODEL)


def current_embed_signature() -> tuple[str, str]:
    """返回 (provider, model) 二元组（小写，去掉空白），未配置则空串。"""
    s = get_settings()
    return ((s.EMBED_PROVIDER or "").strip().lower(), (s.EMBED_MODEL or "").strip())
