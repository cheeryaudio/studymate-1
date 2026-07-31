"""主题（领域标签）的纯逻辑：slug 生成与颜色规范化。

原本在 `app/api/topics.py` 里，被 topic_classifier / topic_clustering /
agent_executor 反向 import。函数很小，但依赖方向的错误跟大小无关。
"""

from __future__ import annotations

import re
import uuid

_SLUG_RE = re.compile(r"[^a-z0-9]+")

DEFAULT_TOPIC_COLOR = "999999"


def slugify(name: str) -> str:
    """名字 → url-safe slug；全中文时退化成随机 slug 保证唯一。"""
    base = _SLUG_RE.sub("-", (name or "").strip().lower()).strip("-")
    base = base[:60]
    if base:
        return base
    return f"topic-{uuid.uuid4().hex[:8]}"


def color_or_default(c: str | None) -> str:
    """把用户/LLM 给的颜色规范成 6 位 hex（不带 #）；非法值退默认灰。"""
    if not c:
        return DEFAULT_TOPIC_COLOR
    s = c.strip().lstrip("#").lower()
    if not re.fullmatch(r"[0-9a-f]{3,8}", s):
        return DEFAULT_TOPIC_COLOR
    return s
