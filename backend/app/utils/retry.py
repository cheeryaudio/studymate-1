# 统一的外部调用重试内核：指数退避 + 抖动 + Retry-After + 瞬时/永久错误分类。
# 全站所有出网调用（LLM / embed / rerank / 翻译 / 检索源 / 下载 / 抓取）都应经此封装，
# 避免因供应商瞬时限流/超时而轻易放弃；并通过 on_retry / contextvar reporter 把重试过程
# 实时上报给前端，让用户看到“正在重试”而非误以为卡死。
from __future__ import annotations

import asyncio
import contextvars
import random
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, TypeVar, Union

import httpx

from app.utils.logger import get_logger

logger = get_logger("retry")

T = TypeVar("T")

# 可重试的 HTTP 状态码：限流 + 网关/服务端瞬时错误。
_RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}

# 兜底关键词：当底层异常被包装成 ProviderError 等、拿不到状态码时，从消息里嗅探瞬时性。
_TRANSIENT_HINTS = (
    "rate limit", "ratelimit", "429", "too many requests", "quota",
    "timeout", "timed out", "temporarily", "overloaded", "unavailable",
    "503", "502", "504", "connection", "reset by peer", "econnreset",
)


@dataclass
class RetryEvent:
    """一次重试前的快照，用于上报给日志 / 任务状态 / 前端。"""
    attempt: int          # 即将进行的是第几次重试（1-based；首次失败后 =1）
    max_attempts: int     # 总尝试次数（含首次）
    delay: float          # 距离下次尝试将等待的秒数
    error: str            # 触发本次重试的错误简述（已截断）
    label: str = ""       # 调用点标签，如 "embed" / "rerank" / "openalex"
    status_code: Optional[int] = None


# 当前执行上下文的重试上报器（由任务执行器 / agent loop 设置）。
# 任何经 retry_async 的调用在重试时都会自动调用它，无需各调用点显式传 on_retry。
_reporter: contextvars.ContextVar[
    "Optional[Callable[[RetryEvent], Union[Awaitable[None], None]]]"
] = contextvars.ContextVar("retry_reporter", default=None)


def set_retry_reporter(
    fn: Optional[Callable[[RetryEvent], Union[Awaitable[None], None]]],
) -> contextvars.Token:
    """设置当前上下文的重试上报器，返回 token 以便 reset。"""
    return _reporter.set(fn)


def reset_retry_reporter(token: contextvars.Token) -> None:
    try:
        _reporter.reset(token)
    except Exception:  # noqa: BLE001 - reset 跨上下文偶发，忽略
        pass


def status_code_of(exc: BaseException) -> Optional[int]:
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    if isinstance(code, int):
        return code
    code = getattr(exc, "status_code", None)
    return code if isinstance(code, int) else None


def is_transient(exc: BaseException) -> bool:
    """瞬时/可重试错误返回 True；鉴权/参数等永久错误返回 False（重试无意义、白费配额）。"""
    code = status_code_of(exc)
    if code is not None:
        if code in _RETRYABLE_STATUS:
            return True
        if 400 <= code < 500:
            return False  # 401/403/404/400/422 等：客户端错误，重试也不会好
        if code >= 500:
            return True
    # 网络层异常都视为瞬时
    if isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.ReadError,
            httpx.WriteError,
            httpx.RemoteProtocolError,
            httpx.PoolTimeout,
            ConnectionError,
            asyncio.TimeoutError,
        ),
    ):
        return True
    # openai SDK 的异常类型名（避免硬依赖具体类，用类名匹配更稳）
    name = type(exc).__name__
    if name in ("APITimeoutError", "APIConnectionError", "RateLimitError",
                "InternalServerError", "APIStatusError"):
        return True
    msg = str(exc).lower()
    return any(h in msg for h in _TRANSIENT_HINTS)


def _retry_after_seconds(exc: BaseException) -> Optional[float]:
    """解析 Retry-After 头（仅支持秒数形式；HTTP-date 形式忽略，退回指数退避）。"""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    try:
        ra = headers.get("Retry-After") or headers.get("retry-after")
    except Exception:  # noqa: BLE001
        return None
    if not ra:
        return None
    try:
        v = float(ra)
        return v if v >= 0 else None
    except (TypeError, ValueError):
        return None


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    *,
    attempts: int = 4,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    is_retryable: Callable[[BaseException], bool] = is_transient,
    on_retry: Optional[Callable[[RetryEvent], Union[Awaitable[None], None]]] = None,
    label: str = "",
) -> T:
    """通用指数退避重试。

    - fn: 无参 async 工厂，每次调用应重新发起请求（不要复用已消费的响应）。
    - attempts: 总尝试次数（含首次）。
    - 仅当 is_retryable(exc) 为真且仍有剩余次数时才重试；否则立即抛出原异常。
    - 退避：优先用响应里的 Retry-After，否则 base_delay * 2**i + 抖动，封顶 max_delay。
    - 每次重试前依次调用 on_retry 与当前上下文 reporter（用于上报前端/任务状态）。
    - 不捕获 asyncio.CancelledError（CancelledError 属 BaseException，except Exception 天然放行）。
    """
    last_exc: Optional[BaseException] = None
    for i in range(attempts):
        try:
            return await fn()
        except Exception as e:  # noqa: BLE001 - 故意宽捕获，由 is_retryable 决定是否重试
            last_exc = e
            if i >= attempts - 1 or not is_retryable(e):
                raise
            ra = _retry_after_seconds(e)
            if ra is not None:
                delay = min(ra, max_delay)
            else:
                delay = min(base_delay * (2 ** i), max_delay)
                delay += random.uniform(0, delay * 0.25)  # 抖动，避免众多任务同步重试
            ev = RetryEvent(
                attempt=i + 1,
                max_attempts=attempts,
                delay=round(delay, 2),
                error=str(e)[:200],
                label=label,
                status_code=status_code_of(e),
            )
            logger.info(
                "[retry] %s 第 %d/%d 次重试，%.2fs 后；原因: %s",
                label or "call", ev.attempt, attempts - 1, ev.delay, ev.error,
            )
            for cb in (on_retry, _reporter.get()):
                if cb is None:
                    continue
                try:
                    res = cb(ev)
                    if asyncio.iscoroutine(res):
                        await res
                except Exception as cb_err:  # noqa: BLE001 - 上报失败不应打断重试
                    logger.warning("[retry] on_retry 回调出错: %s", cb_err)
            await asyncio.sleep(delay)
    assert last_exc is not None  # 循环必然以 return 或 raise 结束，这里仅为类型收敛
    raise last_exc
