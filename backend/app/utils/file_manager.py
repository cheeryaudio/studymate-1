# 基于 STORAGE_BASE_PATH 的文献目录创建与跨阶段文件移动。

import shutil
from pathlib import Path

from app.config import get_settings


def _base() -> Path:
    return Path(get_settings().STORAGE_BASE_PATH).resolve()


def get_paper_path(paper_id: str) -> Path:
    """返回某文献在 `papers/` 下的目录，不存在则创建。"""
    p = _base() / "papers" / paper_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_pending_path(paper_id: str) -> Path:
    """用户待确认文献目录 `pending/`。"""
    p = _base() / "pending" / paper_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_to_vectorize_path(paper_id: str) -> Path:
    """预处理完成、等待向量化的目录 `to_vectorize/`。"""
    p = _base() / "to_vectorize" / paper_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def move_to_pending(paper_id: str, filename: str) -> Path:
    """将文件从 `papers/{id}/` 移至 `pending/{id}/`。"""
    src = get_paper_path(paper_id) / filename
    dest_dir = get_pending_path(paper_id)
    dest = dest_dir / filename
    shutil.move(str(src), str(dest))
    return dest


def move_to_vectorize(paper_id: str, filename: str) -> Path:
    """将文件从 `pending/{id}/`（或调用方约定来源）移至 `to_vectorize/{id}/`。"""
    src = get_pending_path(paper_id) / filename
    dest_dir = get_to_vectorize_path(paper_id)
    dest = dest_dir / filename
    shutil.move(str(src), str(dest))
    return dest


def move_all_pending_files_to_vectorize(paper_id: str) -> list[str]:
    """将 `pending/{paper_id}/` 下所有文件移至 `to_vectorize/{paper_id}/`，返回已移动文件名列表。"""
    pending = get_pending_path(paper_id)
    moved: list[str] = []
    if not pending.exists():
        return moved
    for path in sorted(pending.iterdir()):
        if path.is_file():
            move_to_vectorize(paper_id, path.name)
            moved.append(path.name)
    return moved


def delete_pending_folder(paper_id: str) -> None:
    """删除 `pending/{paper_id}/` 整个目录（若存在）。"""
    p = get_pending_path(paper_id)
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)
