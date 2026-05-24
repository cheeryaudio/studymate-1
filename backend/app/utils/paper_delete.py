# 文献硬删除：数据库、本地目录与 Qdrant 向量一并清理。
from __future__ import annotations

import shutil
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.paper import Paper
from app.models.task import AgentTask
from app.rag.vector_store import VectorStore
from app.utils.file_manager import (
    delete_pending_folder,
    get_paper_path,
    get_to_vectorize_path,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)


async def hard_delete_paper(session: AsyncSession, paper_id: str) -> dict[str, Any]:
    """删除单篇文献。成功返回 ok/title/paper_id；不存在返回 ok=False。"""
    pid = paper_id.strip()
    result = await session.execute(select(Paper).where(Paper.id == pid))
    paper = result.scalar_one_or_none()
    if paper is None:
        return {"ok": False, "error": "not_found", "paper_id": pid}

    title = paper.title or pid
    await session.execute(
        update(AgentTask)
        .where(AgentTask.related_paper_id == pid)
        .values(related_paper_id=None)
    )
    await session.delete(paper)
    await session.commit()

    paper_dir = get_paper_path(pid)
    if paper_dir.exists():
        shutil.rmtree(paper_dir, ignore_errors=True)
    delete_pending_folder(pid)
    to_vectorize_dir = get_to_vectorize_path(pid)
    if to_vectorize_dir.exists():
        shutil.rmtree(to_vectorize_dir, ignore_errors=True)

    try:
        store = VectorStore()
        await store.delete_by_paper_id(pid)
        await store.close()
    except Exception as e:
        logger.warning("[paper_delete] qdrant cleanup failed paper_id=%s: %s", pid, e)

    return {"ok": True, "paper_id": pid, "title": title}
