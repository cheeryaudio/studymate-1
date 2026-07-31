"""断言 helpers：返回 AssertionFn 闭包。

约定：所有 helper 都返回 (passed: bool, message: str)，message 一定要有内容，
要么解释为啥过、要么解释为啥没过，方便看 fail 报告。
"""

from __future__ import annotations

from typing import Any

from evals.types import AssertionFn


def _tool_call_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if e.get("type") == "tool_call"]


def _tool_result_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if e.get("type") == "tool_result"]


def _payload(e: dict[str, Any]) -> dict[str, Any]:
    c = e.get("content") or {}
    return c if isinstance(c, dict) else {}


def has_tool_call(name: str, *, status: str | None = None) -> AssertionFn:
    """工具被调用过；可选 status（去 tool_result 事件里找匹配，因为 tool_call 自身 status 总是 running）。

    status 取值通常是 success / failed / skipped_duplicate。
    """

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        if status is None:
            # 只需要 tool_call 事件出现
            for e in _tool_call_events(events):
                p = _payload(e)
                if (
                    p.get("title") == name
                    or p.get("payload", {}).get("tool_name") == name
                ):
                    return True, f"tool_call '{name}' 出现"
            return False, f"未找到 tool_call '{name}'"
        # 需要校验 status：去 tool_result 事件里找
        for e in _tool_result_events(events):
            p = _payload(e)
            tn = p.get("title") or p.get("payload", {}).get("tool_name")
            if tn != name:
                continue
            if p.get("status") == status:
                return True, f"tool '{name}' 完成（status={status}）"
        return False, f"未找到 tool '{name}' 的 status={status} 结果"

    return check


def has_any_tool_call(*names: str) -> AssertionFn:
    """names 任一工具被调用过即通过；用于"Allen 走 A 路径或 B 路径都行"场景。"""

    name_set = set(names)

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        for e in _tool_call_events(events):
            p = _payload(e)
            tn = p.get("title") or p.get("payload", {}).get("tool_name")
            if tn in name_set:
                return True, f"tool_call '{tn}' 出现（候选 {list(names)}）"
        return False, f"候选 {list(names)} 任一均未出现"

    return check


def no_tool_call(name: str) -> AssertionFn:
    """SSE 流里**不应**出现指定 tool_call（用于"简单查询不该建 plan/不该 review"等）。"""

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        for e in _tool_call_events(events):
            p = _payload(e)
            if p.get("title") == name or p.get("payload", {}).get("tool_name") == name:
                return False, f"不该出现的 tool_call '{name}' 出现了"
        return True, f"tool_call '{name}' 未出现（符合预期）"

    return check


def tool_call_count(
    name: str,
    *,
    min_count: int = 1,
    max_count: int | None = None,
    include_skipped: bool = False,
) -> AssertionFn:
    """指定工具的 tool_call 出现次数在范围内。

    include_skipped=False（默认）只数实际执行的（status != skipped_duplicate）；
    用于"次数 ≤ N"型断言更可靠。
    """

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        n = 0
        skipped = 0
        for e in _tool_call_events(events):
            p = _payload(e)
            tn = p.get("title") or p.get("payload", {}).get("tool_name")
            if tn != name:
                continue
            if p.get("status") == "skipped_duplicate":
                skipped += 1
                if include_skipped:
                    n += 1
            else:
                n += 1
        ok = n >= min_count and (max_count is None or n <= max_count)
        bound = f"[{min_count}..{max_count if max_count is not None else '∞'}]"
        skip_note = f"，另有 {skipped} 次被去重" if skipped else ""
        return ok, f"tool_call '{name}' 执行 {n} 次（要求 {bound}）{skip_note}"

    return check


def parallel_in_some_step(min_count: int = 2) -> AssertionFn:
    """**任一** step 里至少出现 N 个 tool_call（验证并行调用生效）。"""

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        per_step: dict[int, int] = {}
        for e in _tool_call_events(events):
            step = _payload(e).get("payload", {}).get("step")
            if isinstance(step, int):
                per_step[step] = per_step.get(step, 0) + 1
        if not per_step:
            return False, "未发现任何 tool_call"
        max_step, max_n = max(per_step.items(), key=lambda kv: kv[1])
        if max_n >= min_count:
            return (
                True,
                f"step {max_step} 含 {max_n} 个并行 tool_call（要求 ≥{min_count}）",
            )
        return False, (
            f"最大并行度 {max_n} 个 tool_call (step {max_step})，要求 ≥{min_count}"
            f"；每 step 计数={per_step}"
        )

    return check


def has_dedup_skip() -> AssertionFn:
    """SSE 流里出现 tool_call.status='skipped_duplicate'（去重机制工作）。"""

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        for e in _tool_call_events(events):
            if _payload(e).get("status") == "skipped_duplicate":
                return True, "去重事件 skipped_duplicate 出现"
        return False, "未观察到 skipped_duplicate 事件"

    return check


def final_contains(substr: str) -> AssertionFn:
    """最终文本包含子串（大小写敏感）。"""

    def check(_events: list[dict[str, Any]], final_text: str) -> tuple[bool, str]:
        if substr in final_text:
            return True, f"最终文本含 '{substr}'"
        return False, f"最终文本未含 '{substr}'（前 80 字: {final_text[:80]!r}）"

    return check


def final_contains_any(*substrs: str) -> AssertionFn:
    """最终文本包含任一子串。"""

    def check(_events: list[dict[str, Any]], final_text: str) -> tuple[bool, str]:
        for s in substrs:
            if s in final_text:
                return True, f"最终文本含 '{s}'"
        return (
            False,
            f"最终文本未含 {list(substrs)} 任一（前 80 字: {final_text[:80]!r}）",
        )

    return check


def final_min_length(n: int) -> AssertionFn:
    """最终文本字数 ≥ n。"""

    def check(_events: list[dict[str, Any]], final_text: str) -> tuple[bool, str]:
        actual = len(final_text)
        if actual >= n:
            return True, f"最终文本 {actual} 字（≥{n}）"
        return False, f"最终文本仅 {actual} 字（要求 ≥{n}）"

    return check


def no_errors() -> AssertionFn:
    """SSE 流中没有 type=error 事件。"""

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        for e in events:
            if e.get("type") == "error":
                return False, f"出现 error 事件: {str(e.get('content'))[:120]}"
        return True, "无 error 事件"

    return check


def tool_result_data_has_key(name: str, key_path: str) -> AssertionFn:
    """指定工具的 tool_result.payload.data 里点路径 key 存在且非空。"""

    def check(events: list[dict[str, Any]], _final: str) -> tuple[bool, str]:
        for e in _tool_result_events(events):
            p = _payload(e)
            tn = p.get("title") or p.get("payload", {}).get("tool_name")
            if tn != name:
                continue
            data = p.get("payload", {}).get("data") or {}
            cur: Any = data
            for part in key_path.split("."):
                if isinstance(cur, dict):
                    cur = cur.get(part)
                else:
                    cur = None
                    break
            if cur not in (None, "", [], {}):
                return True, f"{name}.data.{key_path} = {str(cur)[:50]!r}"
        return False, f"未找到 {name} 的 tool_result 含 data.{key_path}"

    return check
