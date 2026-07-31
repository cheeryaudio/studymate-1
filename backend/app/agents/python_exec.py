# Sandboxed Python execution for the agent.
#
# Defense-in-depth (Linux only):
#   - subprocess: separate `python -I` process (isolated mode, no PYTHONPATH/HOME)
#   - rlimit:  CPU seconds, address space (memory), file size, open files
#   - timeout: wall-clock via asyncio.wait_for; SIGKILL on overrun
#   - cwd:     pinned to the conversation's workspace dir (files outside are still
#              reachable via absolute paths — we accept this risk; the LLM has
#              no incentive to write outside, and the homelab is single-user)
#
# Not provided (yet): network isolation. Would require nsjail/unshare/firejail
# which are not in the backend image. If you care, document the risk to users.
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from app.agents.workspace import _root_dir
from app.utils.logger import get_logger

logger = get_logger(__name__)


_TRUTHY = {"1", "true", "yes", "on"}


def run_python_enabled() -> bool:
    """Host code exec is OFF unless an operator explicitly opts in.

    Guards against prompt-injection -> host RCE: the tool sits alongside
    web_search / fetch_url, so untrusted content can steer a call here.
    """
    return os.environ.get("ENABLE_RUN_PYTHON", "").strip().lower() in _TRUTHY


def _preexec_limits(cpu_seconds: int, memory_mb: int) -> None:
    """Apply rlimits in the forked child before exec."""
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 2))
        bytes_mem = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (bytes_mem, bytes_mem))
        resource.setrlimit(resource.RLIMIT_FSIZE, (10 * 1024 * 1024, 10 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
        # 阻止 fork bomb
        try:
            resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
        except (ValueError, OSError):
            pass
    except Exception:
        # 最坏情况：rlimit 不支持。仍然有 timeout 兜底。
        pass


def _snapshot_workspace(root: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    for p in root.rglob("*"):
        if p.is_file():
            try:
                out[str(p.relative_to(root))] = p.stat().st_mtime
            except OSError:
                pass
    return out


async def run_python(
    *,
    conversation_id: str,
    code: str,
    timeout_seconds: int = 10,
    memory_mb: int = 512,
) -> dict[str, Any]:
    """运行一段 Python，返回 stdout/stderr/产出文件列表。"""
    if not run_python_enabled():
        logger.warning(
            "[python_exec] refused: ENABLE_RUN_PYTHON not set (host exec disabled)"
        )
        return {
            "ok": False,
            "error": "run_python_disabled",
            "stdout": "",
            "stderr": (
                "run_python is disabled. Set ENABLE_RUN_PYTHON=1 on the backend "
                "to enable host Python execution (single-user trusted hosts only)."
            ),
            "exit_code": None,
            "timed_out": False,
            "new_or_changed_files": [],
            "duration_ms": 0,
        }
    if not code.strip():
        return {
            "ok": False,
            "error": "empty_code",
            "stdout": "",
            "stderr": "",
            "exit_code": None,
            "timed_out": False,
            "new_or_changed_files": [],
            "duration_ms": 0,
        }

    root = _root_dir(conversation_id)
    # 跑前快照，跑完对比，列出新增/修改文件给 agent
    before = _snapshot_workspace(root)

    script_path = root / f"._exec_{uuid.uuid4().hex}.py"
    try:
        script_path.write_text(code, encoding="utf-8")
    except Exception as e:
        return {
            "ok": False,
            "error": f"无法写脚本：{e}",
            "stdout": "",
            "stderr": "",
            "exit_code": None,
            "timed_out": False,
            "new_or_changed_files": [],
            "duration_ms": 0,
        }

    env = {
        # 受限 env：保留 PATH/HOME；屏蔽可能泄漏给子进程的 API key 等
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(root),
        "TMPDIR": str(root),
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }

    cpu_s = max(1, min(int(timeout_seconds), 60))
    mem_mb = max(64, min(int(memory_mb), 2048))

    start = asyncio.get_event_loop().time()
    timed_out = False
    try:
        kwargs: dict[str, Any] = {
            "cwd": str(root),
            "env": env,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }
        if os.name == "posix":
            kwargs["preexec_fn"] = lambda: _preexec_limits(cpu_s, mem_mb)
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(script_path),
            **kwargs,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=cpu_s + 3
            )
        except TimeoutError:
            timed_out = True
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(), timeout=2.0
                )
            except TimeoutError:
                stdout_b, stderr_b = b"", b""
        exit_code = proc.returncode if not timed_out else -1
    except Exception as e:
        logger.exception("[python_exec] subprocess failed")
        return {
            "ok": False,
            "error": f"子进程启动失败：{e}",
            "stdout": "",
            "stderr": "",
            "exit_code": None,
            "timed_out": False,
            "new_or_changed_files": [],
            "duration_ms": 0,
        }
    finally:
        try:
            script_path.unlink(missing_ok=True)
        except OSError:
            pass

    duration_ms = int((asyncio.get_event_loop().time() - start) * 1000)
    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")

    # 截断长输出，避免污染 LLM 上下文
    STDIO_LIMIT = 20_000
    stdout_truncated = len(stdout) > STDIO_LIMIT
    stderr_truncated = len(stderr) > STDIO_LIMIT
    stdout = stdout[:STDIO_LIMIT]
    stderr = stderr[:STDIO_LIMIT]

    after = _snapshot_workspace(root)
    new_or_changed: list[dict[str, Any]] = []
    for rel, mtime in after.items():
        if rel.startswith("._exec_"):
            continue
        prev = before.get(rel)
        if prev is None or mtime > prev + 0.001:
            size = (root / rel).stat().st_size if (root / rel).is_file() else 0
            new_or_changed.append(
                {
                    "path": rel,
                    "size": size,
                    "kind": "new" if prev is None else "modified",
                }
            )

    return {
        "ok": (not timed_out) and exit_code == 0,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "stdout": stdout,
        "stdout_truncated": stdout_truncated,
        "stderr": stderr,
        "stderr_truncated": stderr_truncated,
        "duration_ms": duration_ms,
        "new_or_changed_files": new_or_changed,
        "limits": {
            "cpu_seconds": cpu_s,
            "memory_mb": mem_mb,
        },
    }
