# 通用 URL 抓取与正文抽取：HTML 走 trafilatura，纯文本/JSON 直接返回。
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_settings
from app.utils.logger import get_logger
from app.utils.retry import retry_async

logger = get_logger(__name__)

_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; StudyMate-Agent/1.0)",
    "Accept": "text/html,application/xhtml+xml,application/json,text/plain,*/*;q=0.8",
    "Accept-Language": "zh,en;q=0.8",
}


def _is_allowed_url(url: str) -> tuple[bool, str]:
    try:
        u = urlparse(url)
    except Exception as e:
        return False, f"无法解析 URL: {e}"
    if u.scheme not in ("http", "https"):
        return False, f"仅支持 http/https，收到 {u.scheme!r}"
    if not u.hostname:
        return False, "URL 缺少 host"
    host = u.hostname.lower()
    # 简单 SSRF 防护：拒绝内网/回环/元数据地址
    blocked = (
        "localhost",
        "127.",
        "0.0.0.0",
        "169.254.",  # link-local / cloud metadata
        "10.",
        "172.16.",
        "172.17.",
        "172.18.",
        "172.19.",
        "172.20.",
        "172.21.",
        "172.22.",
        "172.23.",
        "172.24.",
        "172.25.",
        "172.26.",
        "172.27.",
        "172.28.",
        "172.29.",
        "172.30.",
        "172.31.",
        "192.168.",
        "host.docker.internal",
    )
    if host in {"localhost", "0.0.0.0", "host.docker.internal"} or any(
        host.startswith(prefix) for prefix in blocked
    ):
        return False, f"拒绝抓取内网/本机地址：{host}"
    return True, ""


async def fetch_url(
    url: str,
    *,
    max_chars: int | None = None,
    extract: str = "auto",
) -> dict[str, Any]:
    """
    抓取一个 URL 并返回正文。

    extract:
      - "auto"  (默认): HTML 走 trafilatura 抽正文；text/json/markdown 原文返回
      - "text"  : 不做正文抽取，原始 body 文本
      - "html"  : 同上但保留 HTML
    """
    ok, reason = _is_allowed_url(url)
    if not ok:
        raise ValueError(reason)

    settings = get_settings()
    max_bytes = int(settings.FETCH_URL_MAX_BYTES or 2_000_000)
    max_chars = max_chars or 20_000

    async def _call() -> tuple[bytes, str, str, int]:
        async with httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=True,
            headers=_DEFAULT_HEADERS,
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            ctype_ = (
                (resp.headers.get("content-type") or "").lower().split(";")[0].strip()
            )
            # status_code 必须从闭包里传出去：resp 是 _call 的局部变量，
            # 外层 return 处引用不到（历史 bug：NameError on happy path）。
            return resp.content, ctype_, str(resp.url), resp.status_code

    full, ctype, final_url, status_code = await retry_async(
        _call,
        attempts=max(2, int(settings.EXTERNAL_RETRY_ATTEMPTS)),
        base_delay=float(settings.EXTERNAL_RETRY_BASE_DELAY),
        max_delay=float(settings.EXTERNAL_RETRY_MAX_DELAY),
        label="web_fetch",
    )
    raw = full[:max_bytes]
    truncated_bytes = len(full) > max_bytes
    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception as e:
        raise ValueError(f"内容解码失败：{e}")

    extracted: str
    extraction_method = "raw"
    is_html = ctype.startswith("text/html") or ctype.startswith("application/xhtml")
    if extract == "auto" and is_html:
        extracted = _extract_html(text) or text
        extraction_method = "trafilatura" if extracted != text else "raw_html_fallback"
    elif extract == "html":
        extracted = text
        extraction_method = "raw_html"
    else:
        extracted = text

    truncated_chars = len(extracted) > max_chars
    body = extracted[:max_chars]
    return {
        "url": url,
        "final_url": final_url,
        "status_code": status_code,
        "content_type": ctype,
        "extraction_method": extraction_method,
        "bytes_fetched": len(raw),
        "bytes_truncated": truncated_bytes,
        "chars_truncated": truncated_chars,
        "total_chars": len(extracted),
        "content": body,
    }


def _extract_html(html: str) -> str:
    """用 trafilatura 抽正文；失败回退到 None（调用方自决）。"""
    try:
        import trafilatura

        extracted = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=True,
            favor_recall=True,
            no_fallback=False,
        )
        if extracted and extracted.strip():
            return extracted.strip()
    except Exception as e:
        logger.warning("trafilatura 抽取失败: %s", e)
    return ""
