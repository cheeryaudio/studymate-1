# 主题管理：用户/agent 创建的领域分类。
# 论文与主题为多对多；agent 自动归类时 is_auto=true 等待用户审核。
from __future__ import annotations

import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, delete as sa_delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.paper import Paper, PaperStatus
from app.models.topic import PaperTopic, Topic

router = APIRouter()

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(name: str) -> str:
    base = _SLUG_RE.sub("-", (name or "").strip().lower()).strip("-")
    base = base[:60]
    if base:
        return base
    # 全中文/全 unicode 时 ascii slug 会空；用 uuid 前 8 位保证唯一
    import uuid as _uuid

    return f"topic-{_uuid.uuid4().hex[:8]}"


def _color_or_default(c: str | None) -> str:
    if not c:
        return "999999"
    s = c.strip().lstrip("#").lower()
    if not re.fullmatch(r"[0-9a-f]{3,8}", s):
        return "999999"
    return s


class TopicOut(BaseModel):
    id: str
    name: str
    slug: str
    description: str = ""
    color: str = "999999"
    is_auto: bool = False
    paper_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class TopicListResponse(BaseModel):
    items: list[TopicOut]
    total: int


class TopicCreateBody(BaseModel):
    name: str
    description: str = ""
    color: str = ""
    is_auto: bool = False


class TopicUpdateBody(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = None
    is_auto: Optional[bool] = None


class TopicAssignBody(BaseModel):
    paper_ids: list[str] = Field(default_factory=list)
    source: str = "user"
    relevance: float = 1.0


class TopicMergeBody(BaseModel):
    """把 source_id 合并到 target_id：迁移所有 paper_topics 关联，然后删除 source。"""
    source_id: str
    target_id: str


async def _topic_paper_count(session: AsyncSession, topic_id: str) -> int:
    rs = await session.execute(
        select(func.count(PaperTopic.paper_id)).where(PaperTopic.topic_id == topic_id)
    )
    return int(rs.scalar() or 0)


async def _to_out(session: AsyncSession, t: Topic) -> TopicOut:
    return TopicOut(
        id=t.id,
        name=t.name,
        slug=t.slug,
        description=t.description or "",
        color=t.color or "999999",
        is_auto=bool(t.is_auto),
        paper_count=await _topic_paper_count(session, t.id),
        created_at=t.created_at.isoformat() if t.created_at else None,
        updated_at=t.updated_at.isoformat() if t.updated_at else None,
    )


@router.get("", response_model=TopicListResponse)
async def list_topics(
    is_auto: Optional[bool] = Query(None),
    session: AsyncSession = Depends(get_db),
) -> TopicListResponse:
    stmt = select(Topic).order_by(Topic.is_auto.asc(), Topic.name.asc())
    if is_auto is not None:
        stmt = stmt.where(Topic.is_auto == is_auto)
    rs = await session.execute(stmt)
    items = [await _to_out(session, t) for t in rs.scalars().all()]
    return TopicListResponse(items=items, total=len(items))


@router.post("", response_model=TopicOut, status_code=201)
async def create_topic(
    body: TopicCreateBody,
    session: AsyncSession = Depends(get_db),
) -> TopicOut:
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 不能为空")
    if len(name) > 80:
        raise HTTPException(status_code=400, detail="name 不能超过 80 字符")
    slug = _slugify(name)
    rs = await session.execute(
        select(Topic).where((Topic.name == name) | (Topic.slug == slug))
    )
    if rs.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="同名或同 slug 的 topic 已存在")
    t = Topic(
        id=str(uuid.uuid4()),
        name=name,
        slug=slug,
        description=body.description or "",
        color=_color_or_default(body.color),
        is_auto=bool(body.is_auto),
    )
    session.add(t)
    await session.commit()
    await session.refresh(t)
    return await _to_out(session, t)


@router.get("/{topic_id}", response_model=TopicOut)
async def get_topic(
    topic_id: str,
    session: AsyncSession = Depends(get_db),
) -> TopicOut:
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(status_code=404, detail="主题不存在")
    return await _to_out(session, t)


@router.patch("/{topic_id}", response_model=TopicOut)
async def update_topic(
    topic_id: str,
    body: TopicUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> TopicOut:
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(status_code=404, detail="主题不存在")
    if body.name is not None:
        n = body.name.strip()
        if not n:
            raise HTTPException(status_code=400, detail="name 不能为空")
        if n != t.name:
            new_slug = _slugify(n)
            dup = await session.execute(
                select(Topic).where(
                    (Topic.id != t.id) & ((Topic.name == n) | (Topic.slug == new_slug))
                )
            )
            if dup.scalar_one_or_none() is not None:
                raise HTTPException(status_code=409, detail="名称/slug 冲突")
            t.name = n
            t.slug = new_slug
    if body.description is not None:
        t.description = body.description
    if body.color is not None:
        t.color = _color_or_default(body.color)
    if body.is_auto is not None:
        t.is_auto = bool(body.is_auto)
    await session.commit()
    await session.refresh(t)
    return await _to_out(session, t)


@router.delete("/{topic_id}", status_code=204)
async def delete_topic(
    topic_id: str,
    session: AsyncSession = Depends(get_db),
) -> None:
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(status_code=404, detail="主题不存在")
    # paper_topics 行通过 ondelete=CASCADE 自动清理
    await session.delete(t)
    await session.commit()
    return None


@router.post("/{topic_id}/assign", response_model=TopicOut)
async def assign_papers_to_topic(
    topic_id: str,
    body: TopicAssignBody,
    session: AsyncSession = Depends(get_db),
) -> TopicOut:
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(status_code=404, detail="主题不存在")
    if not body.paper_ids:
        raise HTTPException(status_code=400, detail="paper_ids 不能为空")
    # 校验论文存在
    rs = await session.execute(select(Paper.id).where(Paper.id.in_(body.paper_ids)))
    valid_ids = {row[0] for row in rs.all()}
    if not valid_ids:
        raise HTTPException(status_code=404, detail="所有 paper_id 都不存在")
    # 已有的关联跳过
    rs2 = await session.execute(
        select(PaperTopic.paper_id).where(
            (PaperTopic.topic_id == topic_id) & (PaperTopic.paper_id.in_(valid_ids))
        )
    )
    existing = {row[0] for row in rs2.all()}
    to_add = valid_ids - existing
    rel = max(0.0, min(1.0, float(body.relevance)))
    src = (body.source or "user").strip().lower() or "user"
    for pid in to_add:
        session.add(
            PaperTopic(paper_id=pid, topic_id=topic_id, relevance=rel, source=src)
        )
    await session.commit()
    return await _to_out(session, t)


@router.post("/{topic_id}/unassign", response_model=TopicOut)
async def unassign_papers(
    topic_id: str,
    body: TopicAssignBody,
    session: AsyncSession = Depends(get_db),
) -> TopicOut:
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(status_code=404, detail="主题不存在")
    if not body.paper_ids:
        raise HTTPException(status_code=400, detail="paper_ids 不能为空")
    await session.execute(
        sa_delete(PaperTopic).where(
            (PaperTopic.topic_id == topic_id)
            & (PaperTopic.paper_id.in_(body.paper_ids))
        )
    )
    await session.commit()
    return await _to_out(session, t)


@router.get("/{topic_id}/papers")
async def list_topic_papers(
    topic_id: str,
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> dict:
    t = await session.get(Topic, topic_id)
    if t is None:
        raise HTTPException(status_code=404, detail="主题不存在")
    stmt = (
        select(Paper, PaperTopic.relevance, PaperTopic.source)
        .join(PaperTopic, PaperTopic.paper_id == Paper.id)
        .where(PaperTopic.topic_id == topic_id)
        .order_by(PaperTopic.relevance.desc(), Paper.updated_at.desc())
        .limit(limit)
    )
    rs = await session.execute(stmt)
    items = []
    for paper, relevance, source in rs.all():
        items.append(
            {
                "paper_id": paper.id,
                "title": paper.title,
                "status": paper.status.value,
                "relevance_to_topic": float(relevance),
                "classification_source": source,
                "paper_relevance_score": paper.relevance_score,
            }
        )
    return {"topic_id": topic_id, "topic_name": t.name, "items": items}


@router.post("/merge", response_model=TopicOut)
async def merge_topics(
    body: TopicMergeBody,
    session: AsyncSession = Depends(get_db),
) -> TopicOut:
    """把 source topic 的所有关联迁到 target，然后删除 source。常用于合并 agent 自动创建的重复主题。"""
    if body.source_id == body.target_id:
        raise HTTPException(status_code=400, detail="source 与 target 相同")
    src = await session.get(Topic, body.source_id)
    tgt = await session.get(Topic, body.target_id)
    if src is None or tgt is None:
        raise HTTPException(status_code=404, detail="source 或 target 主题不存在")

    # 迁移 paper_topics：避开 target 已有的（保留 target 旧记录）
    rs_existing = await session.execute(
        select(PaperTopic.paper_id).where(PaperTopic.topic_id == tgt.id)
    )
    target_papers = {row[0] for row in rs_existing.all()}
    rs_src = await session.execute(
        select(PaperTopic).where(PaperTopic.topic_id == src.id)
    )
    for pt in rs_src.scalars().all():
        if pt.paper_id in target_papers:
            await session.delete(pt)
        else:
            pt.topic_id = tgt.id
    await session.delete(src)
    await session.commit()
    return await _to_out(session, tgt)


# 用户便捷：导出每篇论文的主题列表
@router.get("/_by-paper/{paper_id}")
async def list_paper_topics(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> dict:
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    stmt = (
        select(Topic, PaperTopic.relevance, PaperTopic.source)
        .join(PaperTopic, PaperTopic.topic_id == Topic.id)
        .where(PaperTopic.paper_id == paper_id)
        .order_by(PaperTopic.relevance.desc())
    )
    rs = await session.execute(stmt)
    items = []
    for topic, relevance, source in rs.all():
        items.append(
            {
                "topic_id": topic.id,
                "name": topic.name,
                "slug": topic.slug,
                "color": topic.color,
                "is_auto": topic.is_auto,
                "relevance": float(relevance),
                "source": source,
            }
        )
    return {"paper_id": paper_id, "items": items}
