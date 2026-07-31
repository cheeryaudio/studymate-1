"""长任务结束后的外部通知（目前支持 Discord webhook）。

Best-effort：任何网络/解析错误都不抛到调用方，主对话流不应被通知失败拖累。
"""

from __future__ import annotations

import httpx

from app.config import get_settings
from app.utils.logger import get_logger

logger = get_logger(__name__)

_HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_DISCORD_TITLE_MAX = 100
_DISCORD_DESC_MAX = 600
_DISCORD_FIELD_VALUE_MAX = 200


def _is_long_task(
    *,
    elapsed_seconds: float,
    tool_call_count: int,
    had_plan: bool,
) -> bool:
    """是否够格被推一条通知。"""
    s = get_settings()
    if had_plan:
        return True
    if tool_call_count >= int(getattr(s, "NOTIFY_LONG_TASK_MIN_TOOLS", 5)):
        return True
    return elapsed_seconds >= float(getattr(s, "NOTIFY_LONG_TASK_MIN_SECONDS", 30.0))


def _truncate(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _conversation_link(conversation_id: str) -> str | None:
    base = (get_settings().NOTIFY_PUBLIC_URL_BASE or "").strip().rstrip("/")
    if not base:
        return None
    # 前端没有 /chat/<id> 路由（会话选择走 store），但贴 /chat 让用户能到对话页，
    # 然后从侧栏点对应会话。后续若加深链接，可改这里。
    return f"{base}/chat"


async def maybe_notify_long_task(
    *,
    conversation_id: str,
    user_message: str,
    final_text: str,
    tool_call_count: int,
    elapsed_seconds: float,
    had_plan: bool,
) -> None:
    """长任务完成后向 Discord webhook 推一条通知。

    入参均为本轮 agent_loop 结束时已知的统计；本函数自己读 settings 决定是否触发。
    任何异常都不向上抛——通知不能影响主对话。
    """
    try:
        settings = get_settings()
        webhook = (settings.NOTIFY_DISCORD_WEBHOOK_URL or "").strip()
        if not webhook:
            return
        if not _is_long_task(
            elapsed_seconds=elapsed_seconds,
            tool_call_count=tool_call_count,
            had_plan=had_plan,
        ):
            return

        title = _truncate(
            (user_message or "").splitlines()[0] if user_message else "Allen 任务完成",
            _DISCORD_TITLE_MAX,
        )
        description = _truncate(final_text or "（无最终文本）", _DISCORD_DESC_MAX)

        embed: dict = {
            "title": f"📌 {title}",
            "description": description,
            "color": 0x4A90E2,
            "fields": [
                {
                    "name": "工具调用",
                    "value": str(tool_call_count),
                    "inline": True,
                },
                {
                    "name": "耗时",
                    "value": f"{elapsed_seconds:.1f}s",
                    "inline": True,
                },
                {
                    "name": "Plan",
                    "value": "✓" if had_plan else "—",
                    "inline": True,
                },
                {
                    "name": "会话",
                    "value": _truncate(
                        f"`{conversation_id[:8]}…`", _DISCORD_FIELD_VALUE_MAX
                    ),
                    "inline": False,
                },
            ],
        }
        link = _conversation_link(conversation_id)
        if link:
            embed["url"] = link

        payload = {
            "username": "Allen · StudyMate",
            "embeds": [embed],
        }

        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            r = await client.post(webhook, json=payload)
            if r.status_code >= 400:
                logger.warning(
                    "[notify] Discord 返回 %s: %s", r.status_code, (r.text or "")[:200]
                )
                return
        logger.info(
            "[notify] Discord 推送成功 conv=%s tools=%d elapsed=%.1fs plan=%s",
            conversation_id,
            tool_call_count,
            elapsed_seconds,
            had_plan,
        )
    except Exception as e:
        logger.warning("[notify] 推送失败（已吞）: %s", e)
