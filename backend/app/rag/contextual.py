# 上下文化分块：嵌入文档片段前前置论文标题（contextual retrieval）。
# 只作用于「文档侧」的嵌入文本；展示/引用用的 payload 仍是原始 chunk 原文。
# query 侧不加前缀（查询本身没有标题语境）。
from __future__ import annotations


def contextual_embed_text(title: str | None, text: str) -> str:
    """构造用于嵌入的文本：标题 + 原文。标题缺失时退回原文。"""
    t = (title or "").strip()
    body = (text or "").strip()
    if not t:
        return body
    return f"{t}\n\n{body}"
