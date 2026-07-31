"""命令行入口：python -m evals

Env：
  EVAL_BACKEND_BASE=http://localhost:8000   target backend
  EVAL_FILTER=basic-,parallel-              逗号分隔的 case_id 前缀过滤；省略=全跑
  EVAL_FAIL_FAST=1                          首个 fail 即停
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

from evals.cases import CASES
from evals.runner import health_check, probe_env, run_case
from evals.types import CaseResult, EvalCase


def _filter_cases(cases: list[EvalCase]) -> list[EvalCase]:
    flt = (os.environ.get("EVAL_FILTER") or "").strip()
    if not flt:
        return cases
    prefixes = [p.strip() for p in flt.split(",") if p.strip()]
    selected = [c for c in cases if any(c.id.startswith(p) for p in prefixes)]
    if not selected:
        print(f"[warn] EVAL_FILTER={flt!r} 没匹配到任何 case；可用 case_id:")
        for c in cases:
            print(f"  - {c.id}")
        sys.exit(1)
    return selected


def _color(s: str, code: str) -> str:
    if not sys.stdout.isatty():
        return s
    return f"\x1b[{code}m{s}\x1b[0m"


def _status_badge(r: CaseResult) -> str:
    if r.skipped:
        return _color("SKIP", "33")
    if r.error:
        return _color("ERROR", "31")
    return _color("PASS", "32") if r.all_pass else _color("FAIL", "31")


def _print_case_result(r: CaseResult) -> None:
    print(
        f"  {_status_badge(r)} [{r.case_id}] {r.case_name} "
        f"({r.elapsed_seconds:.1f}s, events={r.event_count}, final={r.final_text_chars}字)"
    )
    if r.skipped:
        print(f"      跳过：{r.skip_reason}")
        return
    if r.error:
        print(f"      执行错误：{r.error}")
        return
    for a in r.assertion_results:
        prefix = "✓" if a.passed else "✗"
        color = "32" if a.passed else "31"
        print(f"      {_color(prefix, color)} {a.message}")


async def main() -> int:
    print("=" * 70)
    print(" StudyMate Agent Eval ".center(70, "="))
    print("=" * 70)

    ok, msg = await health_check()
    if not ok:
        print(
            _color(
                f"\n[FATAL] {msg}\n请先 docker compose up -d backend 再跑评估。", "31"
            )
        )
        return 2
    print(f"  • {msg}")

    env = probe_env()
    print(f"  • LLM: {env.get('llm_model', '?')}")
    print(
        f"  • Multimodal: "
        f"{'ready' if env.get('multimodal_ready') else 'not configured'}"
        + (
            f" ({env.get('multimodal_vision_model')})"
            if env.get("multimodal_vision_model")
            else ""
        )
    )
    if env.get("probe_error"):
        print(f"  • probe error: {env['probe_error']}")

    cases = _filter_cases(CASES)
    print(f"  • Cases: {len(cases)} / {len(CASES)}")
    print()

    fail_fast = os.environ.get("EVAL_FAIL_FAST") == "1"
    results: list[CaseResult] = []
    start_all = time.monotonic()

    for i, case in enumerate(cases, 1):
        cost_hint = _color(" (expensive)", "33") if case.expensive else ""
        print(f"[{i}/{len(cases)}] {case.id}{cost_hint} …")
        r = await run_case(case, env)
        _print_case_result(r)
        results.append(r)
        if fail_fast and not r.all_pass and not r.skipped:
            print(_color("EVAL_FAIL_FAST=1 触发，中止后续 case。", "33"))
            break
        print()

    elapsed = time.monotonic() - start_all
    total = len(results)
    passed = sum(1 for r in results if r.all_pass)
    failed = sum(1 for r in results if not r.skipped and not r.all_pass)
    skipped = sum(1 for r in results if r.skipped)
    errored = sum(1 for r in results if r.error)

    print("=" * 70)
    print(" Summary ".center(70, "="))
    print("=" * 70)
    print(f"  {_color('PASS', '32')}    {passed}/{total}")
    print(f"  {_color('FAIL', '31')}    {failed}")
    print(f"  {_color('ERROR', '31')}   {errored}")
    print(f"  {_color('SKIP', '33')}    {skipped}")
    print(f"  Wall time: {elapsed:.1f}s")

    if failed or errored:
        print()
        print(_color("失败的 case：", "31"))
        for r in results:
            if r.all_pass or r.skipped:
                continue
            print(f"  - {r.case_id}: {r.case_name}")
            if r.error:
                print(f"      ! {r.error}")
            for a in r.assertion_results:
                if not a.passed:
                    print(f"      ✗ {a.message}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
