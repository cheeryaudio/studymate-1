# 阅读标注 CRUD：按 paper_id 列表，按 id 修改/删除。
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.annotation import Annotation
from app.models.paper import Paper
from app.models.workspace import Workspace

router = APIRouter()


_VALID_COLORS = {"yellow", "green", "blue", "red", "purple", "gray"}


class AnnotationOut(BaseModel):
    id: str
    paper_id: str
    workspace_id: Optional[str] = None
    page: int
    selection_text: str
    occurrence_index: int = 0
    color: str = "yellow"
    note: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class AnnotationListResponse(BaseModel):
    items: list[AnnotationOut]
    total: int


class AnnotationCreateBody(BaseModel):
    paper_id: str
    workspace_id: Optional[str] = None
    page: int = Field(ge=1)
    selection_text: str
    occurrence_index: int = 0
    color: str = "yellow"
    note: str = ""


class AnnotationUpdateBody(BaseModel):
    color: Optional[str] = None
    note: Optional[str] = None


def _to_out(a: Annotation) -> AnnotationOut:
    return AnnotationOut(
        id=a.id,
        paper_id=a.paper_id,
        workspace_id=a.workspace_id,
        page=int(a.page),
        selection_text=a.selection_text or "",
        occurrence_index=int(a.occurrence_index or 0),
        color=a.color or "yellow",
        note=a.note or "",
        created_at=a.created_at.isoformat() if a.created_at else None,
        updated_at=a.updated_at.isoformat() if a.updated_at else None,
    )


@router.get("", response_model=AnnotationListResponse)
async def list_annotations(
    paper_id: str = Query(..., description="按论文 id 过滤"),
    workspace_id: Optional[str] = Query(
        None,
        description="可选：仅列该工作区下的标注；省略则列全部（含未绑定工作区的）",
    ),
    session: AsyncSession = Depends(get_db),
) -> AnnotationListResponse:
    stmt = select(Annotation).where(Annotation.paper_id == paper_id)
    if workspace_id:
        stmt = stmt.where(Annotation.workspace_id == workspace_id)
    stmt = stmt.order_by(Annotation.page.asc(), Annotation.created_at.asc())
    rs = await session.execute(stmt)
    items = [_to_out(a) for a in rs.scalars().all()]
    return AnnotationListResponse(items=items, total=len(items))


@router.post("", response_model=AnnotationOut, status_code=201)
async def create_annotation(
    body: AnnotationCreateBody,
    session: AsyncSession = Depends(get_db),
) -> AnnotationOut:
    text = (body.selection_text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="selection_text 不能为空")
    color = (body.color or "yellow").strip().lower()
    if color not in _VALID_COLORS:
        raise HTTPException(
            status_code=400,
            detail=f"color 必须是 {sorted(_VALID_COLORS)} 之一",
        )
    paper = await session.get(Paper, body.paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="paper 不存在")
    if body.workspace_id:
        ws = await session.get(Workspace, body.workspace_id)
        if ws is None:
            raise HTTPException(status_code=404, detail="workspace 不存在")
    a = Annotation(
        id=str(uuid.uuid4()),
        paper_id=body.paper_id,
        workspace_id=body.workspace_id,
        page=int(body.page),
        selection_text=text,
        occurrence_index=max(0, int(body.occurrence_index)),
        color=color,
        note=(body.note or "").strip(),
    )
    session.add(a)
    await session.commit()
    await session.refresh(a)
    return _to_out(a)


@router.patch("/{annotation_id}", response_model=AnnotationOut)
async def update_annotation(
    annotation_id: str,
    body: AnnotationUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> AnnotationOut:
    a = await session.get(Annotation, annotation_id)
    if a is None:
        raise HTTPException(status_code=404, detail="标注不存在")
    if body.color is not None:
        c = body.color.strip().lower()
        if c not in _VALID_COLORS:
            raise HTTPException(
                status_code=400, detail=f"color 必须是 {sorted(_VALID_COLORS)} 之一"
            )
        a.color = c
    if body.note is not None:
        a.note = body.note
    await session.commit()
    await session.refresh(a)
    return _to_out(a)


@router.delete("/{annotation_id}", status_code=204)
async def delete_annotation(
    annotation_id: str,
    session: AsyncSession = Depends(get_db),
) -> None:
    a = await session.get(Annotation, annotation_id)
    if a is None:
        raise HTTPException(status_code=404, detail="标注不存在")
    await session.delete(a)
    await session.commit()
    return None
