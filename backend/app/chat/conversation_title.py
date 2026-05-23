# 根据用户首条问题生成会话标题。

from __future__ import annotations

import re

from app.config import llm_is_ready, get_settings
from app.providers import ProviderError, get_llm_provider
from app.utils.logger import get_logger

logger = get_logger(__name__)

PLACEHOLDER_TITLES = frozenset({"新会话", "新对话"})
TITLE_MAX_LEN = 48


def is_placeholder_conversation_title(title: str | None) -> bool:
    t = (title or "").strip()
    return not t or t in PLACEHOLDER_TITLES


def sanitize_conversation_title(raw: str, *, max_len: int = TITLE_MAX_LEN) -> str:
    t = re.sub(r"\s+", " ", (raw or "").strip())
    t = t.strip("\"'「」『』《》【】[]()（）")
    if len(t) > max_len:
        t = t[: max_len - 1].rstrip() + "…"
    return t or "新对话"


def fallback_title_from_message(message: str) -> str:
    """无 LLM 时从首条用户消息截取标题。"""
    line = (message or "").strip().splitlines()[0].strip()
    line = re.sub(r"\s+", " ", line)
    return sanitize_conversation_title(line)


async def generate_conversation_title(message: str) -> str:
    """优先用 LLM 精炼标题，失败则回退为截取首行。"""
    text = (message or "").strip()
    if not text:
        return "新对话"

    settings = get_settings()
    if not llm_is_ready(settings):
        return fallback_title_from_message(text)

    prompt = f"""将下面用户的第一个问题提炼为简短的对话标题。
要求：8–24 个汉字或等价长度；概括主题；不要引号、不要句号、不要「标题：」等前缀；只输出标题一行。

用户问题：
{text}"""
    try:
        llm = get_llm_provider()
        raw = await llm.chat(
            [{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=64,
        )
        title = sanitize_conversation_title(raw.splitlines()[0] if raw else "")
        if title and not is_placeholder_conversation_title(title):
            return title
    except (ProviderError, Exception) as e:
        logger.warning("会话标题 LLM 生成失败，使用截取: %s", e)

    return fallback_title_from_message(text)
