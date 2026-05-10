# 文献 REST：分页列表、详情、待定区、状态流转与软删除。

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.paper import Paper, PaperStatus
from app.schemas.papers import (
    DeletePaperResponse,
    PaperListResponse,
    PaperOut,
    PaperStatusPatchBody,
)
from app.utils.file_manager import delete_pending_folder, move_all_pending_files_to_vectorize

router = APIRouter()


def _paper_to_out(p: Paper) -> PaperOut:
    return PaperOut(
        id=p.id,
        title=p.title or "",
        authors=p.authors,
        abstract=p.abstract,
        doi=p.doi,
        arxiv_id=p.arxiv_id,
        url=p.url,
        source=p.source.value if p.source else None,
        local_path=p.local_path,
        status=p.status.value,
        relevance_score=p.relevance_score,
        analysis_summary=p.analysis_summary,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _move_pending_to_vectorize_job(paper_id: str) -> None:
    """BackgroundTasks 同步入口：将 pending 下文件搬到 to_vectorize。"""
    move_all_pending_files_to_vectorize(paper_id)


@router.get("/pending", response_model=list[PaperOut])
async def list_pending_review(
    session: AsyncSession = Depends(get_db),
) -> list[PaperOut]:
    """返回待定区文献（pending_review），按相关性降序。"""
    stmt = (
        select(Paper)
        .where(Paper.status == PaperStatus.pending_review)
        .order_by(Paper.relevance_score.desc().nulls_last(), Paper.created_at.desc())
    )
    result = await session.execute(stmt)
    rows = list(result.scalars().all())
    return [_paper_to_out(p) for p in rows]


@router.get("", response_model=PaperListResponse)
async def list_papers(
    session: AsyncSession = Depends(get_db),
    status: Optional[PaperStatus] = Query(None, description="按状态过滤"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> PaperListResponse:
    """分页文献列表，支持按状态过滤。"""
    filters = []
    if status is not None:
        filters.append(Paper.status == status)
    count_stmt = select(func.count()).select_from(Paper)
    list_stmt = select(Paper).order_by(Paper.created_at.desc())
    if filters:
        count_stmt = count_stmt.where(*filters)
        list_stmt = list_stmt.where(*filters)
    total = int((await session.execute(count_stmt)).scalar_one())
    offset = (page - 1) * page_size
    list_stmt = list_stmt.offset(offset).limit(page_size)
    result = await session.execute(list_stmt)
    rows = list(result.scalars().all())
    return PaperListResponse(
        items=[_paper_to_out(p) for p in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{paper_id}", response_model=PaperOut)
async def get_paper(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> PaperOut:
    """单篇文献详情。"""
    result = await session.execute(select(Paper).where(Paper.id == paper_id))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    return _paper_to_out(paper)


@router.patch("/{paper_id}/status", response_model=PaperOut)
async def patch_paper_status(
    paper_id: str,
    body: PaperStatusPatchBody,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> PaperOut:
    """
    更新文献状态；待定区确认（pending_review→preprocessing）时异步搬迁 pending 文件至 to_vectorize。
    """
    result = await session.execute(select(Paper).where(Paper.id == paper_id))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")

    prev = paper.status
    paper.status = body.status
    paper.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(paper)

    if prev == PaperStatus.pending_review and body.status == PaperStatus.preprocessing:
        background_tasks.add_task(_move_pending_to_vectorize_job, paper_id)

    return _paper_to_out(paper)


@router.delete("/{paper_id}", response_model=DeletePaperResponse)
async def delete_paper(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> DeletePaperResponse:
    """软删除（rejected），并删除 pending 目录下对应文件。"""
    result = await session.execute(select(Paper).where(Paper.id == paper_id))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    paper.status = PaperStatus.rejected
    paper.updated_at = datetime.now(timezone.utc)
    await session.commit()
    delete_pending_folder(paper_id)
    return DeletePaperResponse(success=True)
