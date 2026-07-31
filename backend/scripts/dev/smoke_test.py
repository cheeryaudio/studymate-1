#!/usr/bin/env python3
"""StudyMate 冒烟测试：经 nginx(80) 或直连后端(8000) 验证核心 API。"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost"


def get(path: str, expect: int = 200) -> dict | list | str:
    url = f"{BASE.rstrip('/')}{path}"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read()
            if resp.status != expect:
                raise AssertionError(f"{path} status {resp.status} != {expect}")
            if not body:
                return ""
            ct = resp.headers.get("Content-Type", "")
            if "json" in ct:
                return json.loads(body.decode())
            return body[:200]
    except urllib.error.HTTPError as e:
        raise AssertionError(f"{path} HTTP {e.code}: {e.read()[:200]!r}") from e


def head_ok(path: str) -> None:
    url = f"{BASE.rstrip('/')}{path}"
    req = urllib.request.Request(url, method="HEAD")
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status not in (200, 204):
            raise AssertionError(f"HEAD {path} -> {resp.status}")


def main() -> int:
    ok: list[str] = []
    fail: list[str] = []

    def check(name: str, fn) -> None:
        try:
            fn()
            ok.append(name)
            print(f"  OK  {name}")
        except Exception as e:
            fail.append(f"{name}: {e}")
            print(f"  FAIL {name}: {e}")

    print(f"Base URL: {BASE}\n")

    def health_direct() -> None:
        with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=10) as resp:
            data = json.loads(resp.read().decode())
            if data.get("status") != "ok":
                raise AssertionError(f"health: {data}")

    check("health (backend :8000)", health_direct)
    check("frontend index", lambda: get("/"))
    check("papers list", lambda: get("/api/papers?page=1&page_size=3"))
    check("config readiness", lambda: get("/api/config/readiness"))

    def rag_settings() -> None:
        data = get("/api/config/rag/settings")
        if not isinstance(data, dict):
            raise AssertionError("rag settings not object")
        if "use_rerank" not in data or "top_k" not in data:
            raise AssertionError(f"rag settings missing fields: {data}")
        tk = int(data["top_k"])
        if tk < 1 or tk > 30:
            raise AssertionError(f"top_k out of range: {tk}")

    check("rag settings", rag_settings)
    check("tasks list", lambda: get("/api/tasks?limit=5"))
    check("pdf worker static", lambda: head_ok("/pdf.worker.min.mjs"))

    data = get("/api/papers?page=1&page_size=1")
    items = data.get("items") or []
    if not items:
        fail.append("papers: no items in library")
        print("  FAIL papers: empty library")
    else:
        pid = items[0]["id"]
        lp = (items[0].get("local_path") or "").strip()
        check(f"paper detail {pid[:8]}…", lambda: get(f"/api/papers/{pid}"))
        check(
            f"paper tasks {pid[:8]}…", lambda: get(f"/api/papers/{pid}/tasks?limit=3")
        )
        check(
            f"paper translation {pid[:8]}…",
            lambda: get(f"/api/papers/{pid}/translation"),
        )
        if lp:

            def pdf_ok() -> None:
                url = f"{BASE.rstrip('/')}/api/papers/{pid}/pdf"
                with urllib.request.urlopen(url, timeout=30) as resp:
                    if resp.status != 200:
                        raise AssertionError(f"pdf status {resp.status}")
                    if resp.headers.get("Content-Type", "").find("pdf") < 0:
                        raise AssertionError(
                            f"pdf content-type: {resp.headers.get('Content-Type')}"
                        )

            check(f"paper pdf {pid[:8]}…", pdf_ok)
        else:
            print(f"  SKIP paper pdf (no local_path on sample)")

    check("conversations list", lambda: get("/api/chat/conversations"))

    print(f"\n--- {len(ok)} passed, {len(fail)} failed ---")
    if fail:
        for f in fail:
            print(f"  - {f}")
        return 1
    print("All smoke checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
