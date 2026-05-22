# 加载 Agent 身份与人格（identity.md，类似 OpenClaw 的 identity 预设）。
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.config import get_settings

_IDENTITY_DIR = Path(__file__).resolve().parent / "identity"
_IDENTITY_FILE = _IDENTITY_DIR / "identity.md"

_MODE_SUFFIX: dict[str, str] = {
    "agent": (
        "【当前模式 · Agent】\n"
        "理解用户意图，主动串联系统工具完成任务。"
        "涉及下载确认、批量变更、图谱全库抽取时，先说明风险并请用户确认。"
    ),
    "plan": (
        "【当前模式 · Plan】\n"
        "先把需求拆成可执行步骤，等用户确认计划后再执行安全步骤。"
    ),
    "analyze": (
        "【当前模式 · 文献分析】\n"
        "基于用户已拥有的文献、摘要与检索片段做分析，避免无依据推断。"
    ),
    "ask": "【当前模式 · Ask】\n以回答问题与查库为主；需要系统操作时说明将调用相应工具。",
    "chat": "【当前模式 · Chat】\n以对话为主；与文献库无关时不必强行检索。",
}


@lru_cache
def get_agent_display_name() -> str:
    name = (get_settings().AGENT_DISPLAY_NAME or "Allen").strip()
    return name or "Allen"


@lru_cache
def _load_identity_markdown() -> str:
    if not _IDENTITY_FILE.is_file():
        return (
            f"你是 {get_agent_display_name()}，ScholarMind 的科研工作者与图书管理员型 AI 助手。"
        )
    return _IDENTITY_FILE.read_text(encoding="utf-8").strip()


def agent_identity_prompt(*, mode: str | None = None, extra: str = "") -> str:
    """
    合并 identity.md 与模式后缀，供对话 / RAG / Agent 循环使用。
    Markdown 标题行对模型无妨，便于人工维护。
    """
    parts = [_load_identity_markdown()]
    if mode:
        suffix = _MODE_SUFFIX.get(mode.strip().lower())
        if suffix:
            parts.append(suffix)
    if extra.strip():
        parts.append(extra.strip())
    return "\n\n".join(parts)


def agent_router_preamble() -> str:
    """工具路由器用的极简身份（不做人格扮演，仅对齐名字）。"""
    return (
        f"你是 ScholarMind 工具路由器，为助手 {get_agent_display_name()} 选择要调用的系统工具。"
        "不要回答用户问题，只输出 JSON。"
    )


def agent_loop_operational_rules() -> str:
    """Agent 多步循环在 identity 之外的执行协议（工具 JSON 格式等）。"""
    name = get_agent_display_name()
    return (
        f"你是 {name} 的执行模块，在 ScholarMind 中通过工具操作用户文献库。"
        "你必须通过调用工具完成查库、下载、分析、向量化、外网检索、图谱等，而不是假装无法访问数据库。"
    )


def reload_identity_cache() -> None:
    """开发时修改 identity.md 后调用以重新加载。"""
    _load_identity_markdown.cache_clear()
    get_agent_display_name.cache_clear()
