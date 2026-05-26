"""跑单个 case：HTTP 打 backend，parse SSE，跑断言。"""
from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import httpx

from evals.types import AssertionResult, CaseResult, EvalCase

_BACKEND_BASE = os.environ.get("EVAL_BACKEND_BASE", "http://localhost:8000")
_HTTP_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=30.0)


async def _create_conversation(client: httpx.AsyncClient) -> str:
    resp = await client.post(f"{_BACKEND_BASE}/api/chat/conversations", json={})
    resp.raise_for_status()
    data = resp.json()
    cid = data.get("conversation_id")
    if not cid:
        raise RuntimeError(f"创建会话失败：{data}")
    return cid


async def _stream_and_collect(
    client: httpx.AsyncClient,
    conversation_id: str,
    case: EvalCase,
) -> tuple[list[dict[str, Any]], str]:
    """POST /api/chat/stream，逐行 parse SSE，返回 (events, final_text)。"""
    body: dict[str, Any] = {
        "conversation_id": conversation_id,
        "message": case.user_message,
        "mode": case.mode,
    }
    if case.images:
        body["images"] = case.images

    events: list[dict[str, Any]] = []
    final_chunks: list[str] = []

    async with client.stream(
        "POST",
        f"{_BACKEND_BASE}/api/chat/stream",
        json=body,
        timeout=httpx.Timeout(
            connect=10.0,
            read=float(case.timeout_seconds),
            write=30.0,
            pool=30.0,
        ),
    ) as resp:
        resp.raise_for_status()
        buf = ""
        async for chunk in resp.aiter_text():
            buf += chunk
            while "\n\n" in buf:
                block, _, buf = buf.partition("\n\n")
                for line in block.splitlines():
                    if not line.startswith("data: "):
                        continue
                    payload_str = line[6:].strip()
                    if not payload_str:
                        continue
                    try:
                        ev = json.loads(payload_str)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(ev, dict):
                        continue
                    events.append(ev)
                    if ev.get("type") == "token":
                        c = ev.get("content")
                        if isinstance(c, str):
                            final_chunks.append(c)

    return events, "".join(final_chunks)


async def run_case(case: EvalCase, env_summary: dict[str, str]) -> CaseResult:
    """执行单个 case，返回 CaseResult。"""

    # 跳过判断
    if case.skip_if is not None:
        try:
            skip, reason = case.skip_if(env_summary)
        except Exception as e:
            skip, reason = False, f"skip_if 自身抛错：{e}"
        if skip:
            return CaseResult(
                case_id=case.id,
                case_name=case.name,
                skipped=True,
                skip_reason=reason or "(无理由)",
                error="",
                elapsed_seconds=0.0,
                assertion_results=[],
                event_count=0,
                final_text_chars=0,
            )

    start = time.monotonic()
    events: list[dict[str, Any]] = []
    final_text = ""
    err = ""

    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            conv_id = await _create_conversation(client)
            events, final_text = await _stream_and_collect(client, conv_id, case)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"

    elapsed = time.monotonic() - start

    assertion_results: list[AssertionResult] = []
    if not err:
        for fn in case.assertions:
            try:
                ok, msg = fn(events, final_text)
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"断言自身抛错：{type(e).__name__}: {e}"
            assertion_results.append(AssertionResult(passed=ok, message=msg))

    return CaseResult(
        case_id=case.id,
        case_name=case.name,
        skipped=False,
        skip_reason="",
        error=err,
        elapsed_seconds=elapsed,
        assertion_results=assertion_results,
        event_count=len(events),
        final_text_chars=len(final_text),
    )


async def health_check() -> tuple[bool, str]:
    """跑 eval 前快速 ping backend 确认在线。"""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
            r = await client.get(f"{_BACKEND_BASE}/health")
            r.raise_for_status()
            return True, f"backend 健康 ({_BACKEND_BASE})"
    except Exception as e:  # noqa: BLE001
        return False, f"backend 不可达 ({_BACKEND_BASE}): {type(e).__name__}: {e}"


def probe_env() -> dict[str, str]:
    """直接 import settings 探测当前环境（eval 在 backend 容器内跑，import 安全）。

    返回 dict 用于 case.skip_if 判断；常用 keys：
      - llm_model
      - multimodal_ready ('1' or '')
      - multimodal_vision_model
    """
    info: dict[str, str] = {"backend_base": _BACKEND_BASE}
    try:
        from app.config import get_settings

        s = get_settings()
        info["llm_model"] = (s.LLM_MODEL or "").strip()
        info["multimodal_provider"] = (s.MULTIMODAL_PROVIDER or "").strip()
        info["multimodal_vision_model"] = (s.MULTIMODAL_VISION_MODEL or "").strip()
        has_key = bool((s.MULTIMODAL_API_KEY or "").strip())
        has_base = bool((s.MULTIMODAL_BASE_URL or "").strip())
        provider = info["multimodal_provider"].lower()
        info["multimodal_ready"] = (
            "1" if (provider not in ("", "none") and (has_key or has_base)) else ""
        )
    except Exception as e:  # noqa: BLE001
        info["probe_error"] = f"{type(e).__name__}: {e}"
    return info


__all__ = ["run_case", "health_check", "probe_env"]
