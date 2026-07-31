from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph_agent import GraphAgent
from app.database import AsyncSessionLocal, get_db
from app.models.graph import GraphEntity, GraphRelation
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.queue import enqueue_graph_batch, enqueue_graph_task
from app.utils.logger import get_logger

router = APIRouter()
logger = get_logger(__name__)


class GraphEntityUpdateBody(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    aliases: list[str] | None = None
    description: str | None = None


class GraphRelationCreateBody(BaseModel):
    source_id: str = Field(..., min_length=1)
    target_id: str = Field(..., min_length=1)
    relation_type: str = Field("manual", min_length=1, max_length=64)
    weight: float = Field(1.0, ge=0.1, le=10.0)


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except Exception:
        return []
    return []


def _node_out(e: GraphEntity) -> dict[str, Any]:
    paper_ids = _safe_json_list(e.paper_ids)
    return {
        "id": e.id,
        "name": e.name,
        "type": e.type,
        "aliases": _safe_json_list(e.aliases),
        "importance_score": float(e.importance_score or 0.0),
        "description": e.description or "",
        "paper_count": len(set(paper_ids)),
        "paper_ids": paper_ids,
    }


def _link_out(r: GraphRelation) -> dict[str, Any]:
    paper_ids = _safe_json_list(r.paper_ids)
    return {
        "id": r.id,
        "source": r.source_id,
        "target": r.target_id,
        "source_name": r.source.name if r.source else "",
        "target_name": r.target.name if r.target else "",
        "relation_type": r.relation_type,
        "weight": float(r.weight or 1.0),
        "evidence": _safe_json_list(r.evidence),
        "paper_count": len(set(paper_ids)),
        "paper_ids": paper_ids,
    }


async def _run_graph_task(task_id: str, paper_id: str) -> None:
    async with AsyncSessionLocal() as session:
        t = await session.get(AgentTask, task_id)
        if t is None:
            return
        agent = GraphAgent(session)
        try:
            await agent.execute(t)
            logger.info("[graph] paper=%s task=%s done", paper_id, task_id)
        except Exception as e:
            logger.warning("[graph] paper=%s task=%s failed: %s", paper_id, task_id, e)


async def _run_graph_batch(
    task_ids: list[str], paper_ids: list[str], concurrency: int
) -> None:
    sem = asyncio.Semaphore(max(1, concurrency))

    async def _one(tid: str, pid: str) -> None:
        async with sem:
            await _run_graph_task(tid, pid)

    await asyncio.gather(*[_one(tid, pid) for tid, pid in zip(task_ids, paper_ids)])


@router.get("/data")
async def get_graph_data(
    paper_id: str | None = Query(None),
    min_importance: float = Query(0.6, ge=0.0, le=1.0),
    entity_types: str | None = Query(None),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    types_set = None
    if entity_types:
        types_set = {x.strip() for x in entity_types.split(",") if x.strip()}

    stmt_entities = select(GraphEntity).where(
        GraphEntity.importance_score >= min_importance
    )
    if types_set:
        stmt_entities = stmt_entities.where(GraphEntity.type.in_(types_set))
    rs = await session.execute(stmt_entities)
    entities = list(rs.scalars().all())
    total_nodes = len(entities)

    nodes = []
    node_ids = set()
    for e in entities:
        papers = set(_safe_json_list(e.paper_ids))
        if paper_id and paper_id not in papers:
            continue
        out = _node_out(e)
        nodes.append(out)
        node_ids.add(e.id)

    rs_rel = await session.execute(select(GraphRelation))
    relations = list(rs_rel.scalars().all())
    total_links = len(relations)
    links = []
    for rel in relations:
        if rel.source_id not in node_ids or rel.target_id not in node_ids:
            continue
        papers = set(_safe_json_list(rel.paper_ids))
        if paper_id and paper_id not in papers:
            continue
        links.append(_link_out(rel))

    return {
        "nodes": nodes,
        "links": links,
        "stats": {
            "total_nodes": total_nodes,
            "total_links": total_links,
            "filtered_nodes": len(nodes),
            "filtered_links": len(links),
        },
    }


@router.post("/extract/{paper_id}")
async def extract_graph_by_paper(
    paper_id: str,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")

    task_id = str(uuid.uuid4())
    task = AgentTask(
        id=task_id,
        task_type=TaskType.graph,
        status=TaskStatus.pending,
        input_data={"paper_id": paper_id},
        related_paper_id=paper_id,
    )
    session.add(task)
    await session.commit()
    await enqueue_graph_task(task_id, paper_id)
    return {"task_id": task_id, "status": "pending"}


@router.post("/extract-all")
async def extract_graph_all(
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Paper.id).where(Paper.status == PaperStatus.vectorized)
    rs = await session.execute(stmt)
    paper_ids = [row[0] for row in rs.all()]
    if not paper_ids:
        return {"triggered": 0, "paper_ids": []}

    task_ids: list[str] = []
    for pid in paper_ids:
        task_id = str(uuid.uuid4())
        task_ids.append(task_id)
        session.add(
            AgentTask(
                id=task_id,
                task_type=TaskType.graph,
                status=TaskStatus.pending,
                input_data={"paper_id": pid},
                related_paper_id=pid,
            )
        )
    await session.commit()

    await enqueue_graph_batch(task_ids, paper_ids, 2)
    return {"triggered": len(paper_ids), "paper_ids": paper_ids}


@router.delete("/entity/{entity_id}")
async def delete_graph_entity(
    entity_id: str, session: AsyncSession = Depends(get_db)
) -> dict[str, bool]:
    entity = await session.get(GraphEntity, entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="实体不存在")

    await session.execute(
        delete(GraphRelation).where(
            (GraphRelation.source_id == entity_id)
            | (GraphRelation.target_id == entity_id)
        )
    )
    await session.delete(entity)
    await session.commit()
    return {"success": True}


@router.patch("/entity/{entity_id}")
async def update_graph_entity(
    entity_id: str,
    body: GraphEntityUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    entity = await session.get(GraphEntity, entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="实体不存在")

    if body.name is not None:
        entity.name = body.name.strip()
    if body.aliases is not None:
        cleaned = [x.strip() for x in body.aliases if x.strip()]
        entity.aliases = json.dumps(list(dict.fromkeys(cleaned)), ensure_ascii=False)
    if body.description is not None:
        entity.description = body.description.strip()

    await session.commit()
    await session.refresh(entity)
    return _node_out(entity)


@router.post("/relation")
async def create_graph_relation(
    body: GraphRelationCreateBody,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if body.source_id == body.target_id:
        raise HTTPException(status_code=400, detail="不能连接同一个实体")

    source = await session.get(GraphEntity, body.source_id)
    target = await session.get(GraphEntity, body.target_id)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="实体不存在")

    relation_type = body.relation_type.strip() or "manual"
    stmt = select(GraphRelation).where(
        GraphRelation.source_id == body.source_id,
        GraphRelation.target_id == body.target_id,
        GraphRelation.relation_type == relation_type,
    )
    existing = (await session.execute(stmt)).scalars().first()
    if existing is not None:
        existing.weight = body.weight
        rel = existing
    else:
        rel = GraphRelation(
            source_id=body.source_id,
            target_id=body.target_id,
            relation_type=relation_type,
            weight=body.weight,
            evidence=json.dumps(["manual"], ensure_ascii=False),
            paper_ids="[]",
        )
        session.add(rel)

    await session.commit()
    await session.refresh(rel)
    return _link_out(rel)


@router.get("/entity/{entity_id}")
async def get_graph_entity_detail(
    entity_id: str, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    entity = await session.get(GraphEntity, entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="实体不存在")

    rel_stmt = select(GraphRelation).where(
        (GraphRelation.source_id == entity_id) | (GraphRelation.target_id == entity_id)
    )
    rel_rs = await session.execute(rel_stmt)
    relations = list(rel_rs.scalars().all())

    paper_ids = set(_safe_json_list(entity.paper_ids))
    for rel in relations:
        paper_ids.update(_safe_json_list(rel.paper_ids))

    papers: list[dict[str, Any]] = []
    if paper_ids:
        p_rs = await session.execute(select(Paper).where(Paper.id.in_(list(paper_ids))))
        for p in p_rs.scalars().all():
            papers.append(
                {
                    "id": p.id,
                    "title": p.title or "",
                    "authors": p.authors,
                    "abstract": p.abstract,
                    "status": p.status.value if p.status else "",
                    "created_at": p.created_at,
                    "updated_at": p.updated_at,
                }
            )

    return {
        "entity": _node_out(entity),
        "relations": [_link_out(r) for r in relations],
        "papers": papers,
    }
