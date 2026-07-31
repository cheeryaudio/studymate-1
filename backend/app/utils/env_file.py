# 合并写入 .env：仅追加或替换涉及的 KEY，保留其他行。
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal


def merge_env_updates(env_path: Path, updates: dict[str, str]) -> None:
    """updates 中的每个 KEY 若在文件中存在则替换整行；否则追加到文件末尾。"""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    seen_keys: set[str] = set()
    out_lines: list[str] = []

    if env_path.is_file():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            stripped = raw.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k in updates:
                    out_lines.append(f"{k}={updates[k]}")
                    seen_keys.add(k)
                    continue
            out_lines.append(raw)

    for k, v in updates.items():
        if k not in seen_keys:
            out_lines.append(f"{k}={v}")

    text = "\n".join(out_lines)
    if text and not text.endswith("\n"):
        text += "\n"
    env_path.write_text(text, encoding="utf-8")


def _prune_old_backups(env_path: Path, keep: int = 5) -> None:
    """保留最近 keep 个 .env.bak.* 备份，其余删除。"""
    parent = env_path.parent
    name = env_path.name
    backups = sorted(
        parent.glob(f"{name}.bak.*"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in backups[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


async def safe_apply_env_updates(
    env_path: Path,
    updates: dict[str, str],
    *,
    probe: Literal["llm", "embed", "rerank", "none"] = "none",
    reload_settings: Callable[[], Any] | None = None,
    clear_provider_caches: Callable[[], Any] | None = None,
    probe_callable: Callable[[], Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """原子改写 .env：备份 → 合并 → reload → 可选探活 → 失败回滚。

    返回 dict：
      ok: bool — 改动是否成功生效
      rolled_back: bool — 是否因探活/重载失败而回滚
      backup_path: 备份文件绝对路径（若曾经存在 .env）或 None
      error: 失败信息（成功时为空）
      probe_kind: 实际执行的探活类型
    """
    env_path = Path(env_path)
    existed = env_path.is_file()
    ts = datetime.utcnow().strftime("%Y%m%d-%H%M%SZ")
    backup_path = env_path.parent / f"{env_path.name}.bak.{ts}" if existed else None

    if existed and backup_path is not None:
        backup_path.write_bytes(env_path.read_bytes())

    def _rollback() -> None:
        if existed and backup_path is not None and backup_path.is_file():
            env_path.write_bytes(backup_path.read_bytes())
        elif not existed and env_path.is_file():
            try:
                env_path.unlink()
            except OSError:
                pass
        if reload_settings is not None:
            try:
                reload_settings()
            except Exception:
                pass
        if clear_provider_caches is not None:
            try:
                clear_provider_caches()
            except Exception:
                pass

    try:
        merge_env_updates(env_path, updates)
        if reload_settings is not None:
            reload_settings()
        if clear_provider_caches is not None:
            clear_provider_caches()
        if probe_callable is not None and probe != "none":
            result = probe_callable()
            if asyncio.iscoroutine(result):
                await result
    except Exception as e:
        _rollback()
        return {
            "ok": False,
            "rolled_back": True,
            "backup_path": str(backup_path) if backup_path else None,
            "error": str(e),
            "probe_kind": probe,
        }

    _prune_old_backups(env_path, keep=5)
    return {
        "ok": True,
        "rolled_back": False,
        "backup_path": str(backup_path) if backup_path else None,
        "error": "",
        "probe_kind": probe,
    }
