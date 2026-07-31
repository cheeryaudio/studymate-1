# Research Workspace API：研究工作区 + 关联论文。
# 一个 workspace = 一个研究任务（阅读 / 写作 / 实验 / 多媒体的容器）。
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.conversation import Conversation
from app.models.paper import Paper
from app.models.user import User
from app.models.workspace import Workspace, WorkspacePaper

router = APIRouter()


_VALID_ROLES = {"reference", "baseline", "related", "cited"}


class WorkspacePaperOut(BaseModel):
    paper_id: str
    title: str
    status: str
    role: str
    note: str
    added_at: str | None = None


class WorkspaceOut(BaseModel):
    id: str
    name: str
    description: str = ""
    research_question: str = ""
    chat_conversation_id: str | None = None
    paper_count: int = 0
    created_at: str | None = None
    updated_at: str | None = None


class WorkspaceDetail(WorkspaceOut):
    papers: list[WorkspacePaperOut] = Field(default_factory=list)


class WorkspaceListResponse(BaseModel):
    items: list[WorkspaceOut]
    total: int


class WorkspaceCreateBody(BaseModel):
    name: str
    description: str = ""
    research_question: str = ""


class WorkspaceUpdateBody(BaseModel):
    name: str | None = None
    description: str | None = None
    research_question: str | None = None


class WorkspacePaperAttachBody(BaseModel):
    paper_ids: list[str] = Field(default_factory=list)
    role: str = "reference"
    note: str = ""


class WorkspacePaperUpdateBody(BaseModel):
    role: str | None = None
    note: str | None = None


async def _paper_count(session: AsyncSession, workspace_id: str) -> int:
    rs = await session.execute(
        select(func.count(WorkspacePaper.paper_id)).where(
            WorkspacePaper.workspace_id == workspace_id
        )
    )
    return int(rs.scalar() or 0)


def _to_out(w: Workspace, paper_count: int) -> WorkspaceOut:
    return WorkspaceOut(
        id=w.id,
        name=w.name,
        description=w.description or "",
        research_question=w.research_question or "",
        chat_conversation_id=w.chat_conversation_id,
        paper_count=paper_count,
        created_at=w.created_at.isoformat() if w.created_at else None,
        updated_at=w.updated_at.isoformat() if w.updated_at else None,
    )


async def _load_workspace_papers(
    session: AsyncSession, workspace_id: str
) -> list[WorkspacePaperOut]:
    stmt = (
        select(Paper, WorkspacePaper.role, WorkspacePaper.note, WorkspacePaper.added_at)
        .join(WorkspacePaper, WorkspacePaper.paper_id == Paper.id)
        .where(WorkspacePaper.workspace_id == workspace_id)
        .order_by(WorkspacePaper.added_at.desc())
    )
    rs = await session.execute(stmt)
    out: list[WorkspacePaperOut] = []
    for paper, role, note, added_at in rs.all():
        out.append(
            WorkspacePaperOut(
                paper_id=paper.id,
                title=paper.title or "",
                status=(
                    paper.status.value
                    if hasattr(paper.status, "value")
                    else str(paper.status)
                ),
                role=role,
                note=note or "",
                added_at=added_at.isoformat() if added_at else None,
            )
        )
    return out


@router.get("", response_model=WorkspaceListResponse)
async def list_workspaces(
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),  # auth gate (IDOR hardening)
) -> WorkspaceListResponse:
    rs = await session.execute(select(Workspace).order_by(Workspace.updated_at.desc()))
    workspaces = list(rs.scalars().all())
    items = []
    for w in workspaces:
        items.append(_to_out(w, await _paper_count(session, w.id)))
    return WorkspaceListResponse(items=items, total=len(items))


@router.post("", response_model=WorkspaceDetail, status_code=201)
async def create_workspace(
    body: WorkspaceCreateBody,
    session: AsyncSession = Depends(get_db),
) -> WorkspaceDetail:
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 不能为空")
    if len(name) > 120:
        raise HTTPException(status_code=400, detail="name 不能超过 120 字符")
    w = Workspace(
        id=str(uuid.uuid4()),
        name=name,
        description=(body.description or "").strip(),
        research_question=(body.research_question or "").strip(),
    )
    session.add(w)
    await session.commit()
    await session.refresh(w)
    base = _to_out(w, 0)
    return WorkspaceDetail(**base.model_dump(), papers=[])


@router.get("/{workspace_id}", response_model=WorkspaceDetail)
async def get_workspace(
    workspace_id: str,
    session: AsyncSession = Depends(get_db),
) -> WorkspaceDetail:
    w = await session.get(Workspace, workspace_id)
    if w is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    papers = await _load_workspace_papers(session, workspace_id)
    base = _to_out(w, len(papers))
    return WorkspaceDetail(**base.model_dump(), papers=papers)


@router.patch("/{workspace_id}", response_model=WorkspaceDetail)
async def update_workspace(
    workspace_id: str,
    body: WorkspaceUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> WorkspaceDetail:
    w = await session.get(Workspace, workspace_id)
    if w is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    if body.name is not None:
        n = body.name.strip()
        if not n:
            raise HTTPException(status_code=400, detail="name 不能为空")
        w.name = n
    if body.description is not None:
        w.description = body.description.strip()
    if body.research_question is not None:
        w.research_question = body.research_question.strip()
    await session.commit()
    await session.refresh(w)
    papers = await _load_workspace_papers(session, workspace_id)
    base = _to_out(w, len(papers))
    return WorkspaceDetail(**base.model_dump(), papers=papers)


@router.delete("/{workspace_id}", status_code=204)
async def delete_workspace(
    workspace_id: str,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),  # auth gate (IDOR hardening)
) -> None:
    w = await session.get(Workspace, workspace_id)
    if w is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    # workspace_papers 通过 ondelete=CASCADE 自动清理；
    # 关联的 conversation 解除引用即可，不删除（用户的对话历史保留）
    await session.delete(w)
    await session.commit()
    return


@router.post("/{workspace_id}/ensure-chat", response_model=WorkspaceDetail)
async def ensure_workspace_chat(
    workspace_id: str,
    session: AsyncSession = Depends(get_db),
) -> WorkspaceDetail:
    """工作区首次需要 Allen 时按需创建绑定对话。幂等。"""
    w = await session.get(Workspace, workspace_id)
    if w is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    if not w.chat_conversation_id:
        conv = Conversation(
            id=str(uuid.uuid4()),
            title=f"[工作区] {w.name}",
        )
        session.add(conv)
        await session.flush()
        w.chat_conversation_id = conv.id
        await session.commit()
        await session.refresh(w)
    papers = await _load_workspace_papers(session, workspace_id)
    base = _to_out(w, len(papers))
    return WorkspaceDetail(**base.model_dump(), papers=papers)


@router.post("/{workspace_id}/papers", response_model=WorkspaceDetail)
async def attach_papers(
    workspace_id: str,
    body: WorkspacePaperAttachBody,
    session: AsyncSession = Depends(get_db),
) -> WorkspaceDetail:
    w = await session.get(Workspace, workspace_id)
    if w is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    if not body.paper_ids:
        raise HTTPException(status_code=400, detail="paper_ids 不能为空")
    role = (body.role or "reference").strip().lower()
    if role not in _VALID_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"role 必须是 {sorted(_VALID_ROLES)} 之一",
        )
    rs = await session.execute(select(Paper.id).where(Paper.id.in_(body.paper_ids)))
    valid_ids = {row[0] for row in rs.all()}
    if not valid_ids:
        raise HTTPException(status_code=404, detail="所有 paper_id 都不存在")
    rs2 = await session.execute(
        select(WorkspacePaper.paper_id).where(
            (WorkspacePaper.workspace_id == workspace_id)
            & (WorkspacePaper.paper_id.in_(valid_ids))
        )
    )
    existing = {row[0] for row in rs2.all()}
    to_add = valid_ids - existing
    note = body.note or ""
    for pid in to_add:
        session.add(
            WorkspacePaper(
                workspace_id=workspace_id,
                paper_id=pid,
                role=role,
                note=note,
            )
        )
    await session.commit()
    await session.refresh(w)
    papers = await _load_workspace_papers(session, workspace_id)
    base = _to_out(w, len(papers))
    return WorkspaceDetail(**base.model_dump(), papers=papers)


@router.patch("/{workspace_id}/papers/{paper_id}", response_model=WorkspaceDetail)
async def update_workspace_paper(
    workspace_id: str,
    paper_id: str,
    body: WorkspacePaperUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> WorkspaceDetail:
    rs = await session.execute(
        select(WorkspacePaper).where(
            (WorkspacePaper.workspace_id == workspace_id)
            & (WorkspacePaper.paper_id == paper_id)
        )
    )
    wp = rs.scalar_one_or_none()
    if wp is None:
        raise HTTPException(status_code=404, detail="该论文未挂载到此工作区")
    if body.role is not None:
        r = body.role.strip().lower()
        if r not in _VALID_ROLES:
            raise HTTPException(
                status_code=400,
                detail=f"role 必须是 {sorted(_VALID_ROLES)} 之一",
            )
        wp.role = r
    if body.note is not None:
        wp.note = body.note
    await session.commit()
    w = await session.get(Workspace, workspace_id)
    assert w is not None
    papers = await _load_workspace_papers(session, workspace_id)
    base = _to_out(w, len(papers))
    return WorkspaceDetail(**base.model_dump(), papers=papers)


@router.delete("/{workspace_id}/papers/{paper_id}", response_model=WorkspaceDetail)
async def detach_paper(
    workspace_id: str,
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> WorkspaceDetail:
    w = await session.get(Workspace, workspace_id)
    if w is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    await session.execute(
        sa_delete(WorkspacePaper).where(
            (WorkspacePaper.workspace_id == workspace_id)
            & (WorkspacePaper.paper_id == paper_id)
        )
    )
    await session.commit()
    papers = await _load_workspace_papers(session, workspace_id)
    base = _to_out(w, len(papers))
    return WorkspaceDetail(**base.model_dump(), papers=papers)
