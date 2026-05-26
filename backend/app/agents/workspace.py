# Per-conversation agent workspace: a confined directory the agent can read/write/list/delete inside.
# Goal: let Allen actually *make* things (drafts, tables, plans, intermediate notes) that persist across turns.
#
# Safety: every path is resolved relative to the conversation's own root and rejected if it escapes
# via symlink or traversal. Writes are capped by WORKSPACE_MAX_FILE_BYTES.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import get_settings


@dataclass(frozen=True)
class WorkspaceFileInfo:
    path: str           # 相对路径（相对会话 workspace 根）
    size: int
    is_dir: bool
    modified_at: str


def _root_dir(conversation_id: str) -> Path:
    """Resolve the absolute workspace root for a given conversation."""
    cid = (conversation_id or "").strip()
    if not cid or "/" in cid or ".." in cid:
        raise ValueError(f"invalid conversation_id: {conversation_id!r}")
    base = Path(get_settings().STORAGE_BASE_PATH or "./storage").resolve()
    root = (base / "workspaces" / cid).resolve()
    # 保证 root 在 storage 下，防止任何配置异常逃出
    if base not in root.parents and base != root.parent.parent:
        raise ValueError("workspace root escaped storage base")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_join(conversation_id: str, rel_path: str) -> Path:
    """Resolve a user-given relative path under the conv workspace; reject escape."""
    root = _root_dir(conversation_id)
    rp = (rel_path or "").strip().lstrip("/")
    if not rp:
        return root
    if ".." in Path(rp).parts:
        raise ValueError(f"path contains '..': {rel_path!r}")
    target = (root / rp).resolve()
    # 必须仍在 workspace root 下（resolve 后判断；可以打破符号链接 attack）
    if root not in target.parents and target != root:
        raise ValueError(f"path escaped workspace: {rel_path!r}")
    return target


def list_files(conversation_id: str, rel_path: str = "") -> list[WorkspaceFileInfo]:
    target = _safe_join(conversation_id, rel_path)
    if not target.exists():
        return []
    if target.is_file():
        # 单文件 list 也按目录返回它自身
        stat = target.stat()
        return [
            WorkspaceFileInfo(
                path=str(target.relative_to(_root_dir(conversation_id))),
                size=stat.st_size,
                is_dir=False,
                modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            )
        ]
    out: list[WorkspaceFileInfo] = []
    root = _root_dir(conversation_id)
    for p in sorted(target.rglob("*")):
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        stat = p.stat()
        out.append(
            WorkspaceFileInfo(
                path=str(rel),
                size=stat.st_size,
                is_dir=p.is_dir(),
                modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            )
        )
    return out


def read_file(conversation_id: str, rel_path: str, max_chars: int = 50_000) -> dict[str, Any]:
    target = _safe_join(conversation_id, rel_path)
    if not target.is_file():
        raise FileNotFoundError(f"workspace 文件不存在：{rel_path}")
    raw = target.read_bytes()
    total = len(raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        # 二进制：只回报基本信息，让 agent 知道不要把字节灌回 LLM
        return {
            "path": str(target.relative_to(_root_dir(conversation_id))),
            "total_bytes": total,
            "is_text": False,
            "content": None,
            "truncated": False,
        }
    truncated = len(text) > max_chars
    body = text[:max_chars]
    return {
        "path": str(target.relative_to(_root_dir(conversation_id))),
        "total_bytes": total,
        "is_text": True,
        "content": body,
        "truncated": truncated,
        "total_chars": len(text),
    }


def write_file(
    conversation_id: str,
    rel_path: str,
    content: str,
    *,
    append: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    max_bytes = max(1024, int(settings.WORKSPACE_MAX_FILE_BYTES or 1_000_000))
    data = content.encode("utf-8")
    if len(data) > max_bytes:
        raise ValueError(
            f"内容超过 workspace 单文件上限 {max_bytes} 字节（当前 {len(data)}）。"
            "拆成多次写入或拆文件"
        )
    target = _safe_join(conversation_id, rel_path)
    if target.is_dir():
        raise ValueError(f"目标是目录：{rel_path}")
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "ab" if append else "wb"
    with target.open(mode) as f:
        f.write(data)
    final = target.stat().st_size
    return {
        "path": str(target.relative_to(_root_dir(conversation_id))),
        "size": final,
        "appended": append,
    }


def delete_path(conversation_id: str, rel_path: str) -> dict[str, Any]:
    target = _safe_join(conversation_id, rel_path)
    root = _root_dir(conversation_id)
    if target == root:
        raise ValueError("不能删除 workspace 根目录")
    if not target.exists():
        return {"deleted": False, "path": rel_path, "reason": "not_found"}
    if target.is_file():
        target.unlink()
        return {"deleted": True, "path": rel_path, "kind": "file"}
    # 目录：递归删
    import shutil
    shutil.rmtree(target)
    return {"deleted": True, "path": rel_path, "kind": "dir"}


def workspace_summary(conversation_id: str) -> dict[str, Any]:
    """便捷：单次 system-prompt 注入用的 workspace 简报。"""
    root = _root_dir(conversation_id)
    files = list_files(conversation_id, "")
    file_only = [f for f in files if not f.is_dir]
    return {
        "root": str(root),
        "file_count": len(file_only),
        "total_bytes": sum(f.size for f in file_only),
    }
