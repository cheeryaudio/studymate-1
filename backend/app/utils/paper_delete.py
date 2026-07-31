# 文献硬删除：数据库、本地目录与 Qdrant 向量一并清理。
from __future__ import annotations

import shutil
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask
from app.rag.vector_store import VectorStore
from app.utils.file_manager import (
    delete_pending_folder,
    get_paper_path,
    get_to_vectorize_path,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)


async def mark_paper_failed(paper_id: str, reason: str) -> None:
    """流水线失败时把 paper.status 设为 ``rejected``，避免 UI 永远卡在
    preprocessing 且不让 scheduler 的 stuck-recover 无限重试。reason 仅用作日志。

    ⚠ 历史 bug：曾经写 ``PaperStatus.failed`` 但 enum 里没这个值，每次都
    AttributeError 被外层 except 吞掉，函数完全没生效。改用 ``rejected``。
    """
    try:
        async with AsyncSessionLocal() as db:
            paper = await db.get(Paper, paper_id)
            if paper is None:
                return
            paper.status = PaperStatus.rejected
            paper.updated_at = datetime.now(UTC)
            await db.commit()
            logger.warning(
                "[pipeline] paper=%s 标记为 rejected：%s", paper_id, reason[:200]
            )
    except Exception as e:
        logger.error("[pipeline] 标记 paper=%s rejected 失败：%s", paper_id, e)


async def hard_delete_paper(session: AsyncSession, paper_id: str) -> dict[str, Any]:
    """删除单篇文献。成功返回 ok/title/paper_id；不存在返回 ok=False。"""
    pid = paper_id.strip()
    result = await session.execute(select(Paper).where(Paper.id == pid))
    paper = result.scalar_one_or_none()
    if paper is None:
        return {"ok": False, "error": "not_found", "paper_id": pid}

    title = paper.title or pid
    # 在删除 ORM 行之前读出 embed 元数据，用于定位向量所在集合
    embed_provider = paper.embed_provider
    embed_model = paper.embed_model
    embed_collection = paper.embed_collection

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

    # 优先使用向量化时持久化的精确集合名；旧数据再按 provider/model 或当前设置回退。
    from app.rag.collection_names import (
        chunks_collection_for,
        current_chunks_collection,
    )

    targets: list[str] = []
    if embed_collection:
        targets.append(embed_collection)
    elif embed_provider and embed_model:
        targets.append(chunks_collection_for(embed_provider, embed_model))
    else:
        targets.append(current_chunks_collection())

    for coll in targets:
        try:
            store = VectorStore(collection=coll)
            await store.delete_by_paper_id(pid)
            await store.close()
        except Exception as e:
            logger.warning(
                "[paper_delete] qdrant cleanup failed paper_id=%s collection=%s: %s",
                pid,
                coll,
                e,
            )

    return {"ok": True, "paper_id": pid, "title": title}
