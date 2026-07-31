"""EvalCase / CaseResult / Assertion 类型定义。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# Assertion 接受 (events, final_text) → (passed, message)
#   events: SSE 流里所有 parsed 出来的 {"type":..., "content":...} dict
#   final_text: 所有 type==token 的 content 拼接
AssertionFn = Callable[[list[dict[str, Any]], str], tuple[bool, str]]


@dataclass
class EvalCase:
    id: str
    name: str
    user_message: str
    mode: str = "agent"
    images: list[str] = field(default_factory=list)
    assertions: list[AssertionFn] = field(default_factory=list)
    # 跳过：lambda env → (skip, reason)；用于条件 case（如 vision 在没配多模态时跳过）
    skip_if: Callable[[dict[str, str]], tuple[bool, str]] | None = None
    timeout_seconds: int = 180
    # 期望该 case 高 token 消耗（提示用户）；纯展示，不影响 pass/fail
    expensive: bool = False


@dataclass
class AssertionResult:
    passed: bool
    message: str


@dataclass
class CaseResult:
    case_id: str
    case_name: str
    skipped: bool
    skip_reason: str
    error: str  # 非空表示 case 执行过程中抛了未捕获异常（HTTP / parse 失败等）
    elapsed_seconds: float
    assertion_results: list[AssertionResult]
    event_count: int
    final_text_chars: int

    @property
    def all_pass(self) -> bool:
        if self.skipped or self.error:
            return False
        return all(a.passed for a in self.assertion_results)

    @property
    def status_str(self) -> str:
        if self.skipped:
            return "SKIP"
        if self.error:
            return "ERROR"
        return "PASS" if self.all_pass else "FAIL"
