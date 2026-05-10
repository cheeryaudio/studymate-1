# Agent 任务：查询、详情、检索与向量化后台任务入队。

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.orchestrator import Orchestrator
from app.database import AsyncSessionLocal, get_db
from app.models.task import AgentTask, TaskStatus, TaskType
from app.schemas.tasks import (
    SearchTaskCreateBody,
    SearchTaskQueuedResponse,
    TaskDetailOut,
    TaskListResponse,
    TaskOut,
    VectorizeTaskQueuedResponse,
)

router = APIRouter()


def _task_to_out(t: AgentTask) -> TaskOut:
    return TaskOut(
        id=t.id,
        task_type=t.task_type.value,
        status=t.status.value,
        input_data=t.input_data,
        output_data=t.output_data,
        error_message=t.error_message,
        related_paper_id=t.related_paper_id,
        created_at=t.created_at,
        started_at=t.started_at,
        finished_at=t.finished_at,
    )


def _task_to_detail(t: AgentTask) -> TaskDetailOut:
    return TaskDetailOut(
        id=t.id,
        task_type=t.task_type.value,
        status=t.status.value,
        input_data=t.input_data,
        output_data=t.output_data,
        error_message=t.error_message,
        related_paper_id=t.related_paper_id,
        created_at=t.created_at,
        started_at=t.started_at,
        finished_at=t.finished_at,
    )


async def _background_search(task_id: str) -> None:
    async with AsyncSessionLocal() as session:
        t = await session.get(AgentTask, task_id)
        if t is None or not t.input_data:
            return
        inp = t.input_data
        orch = Orchestrator(session)
        await orch.dispatch_search(
            str(inp["query"]),
            list(inp.get("sources") or ["arxiv"]),
            int(inp.get("max_results", 10)),
            api_task_id=task_id,
        )


async def _background_vectorize(task_id: str, paper_id: str) -> None:
    async with AsyncSessionLocal() as session:
        orch = Orchestrator(session)
        await orch.dispatch_vectorize(paper_id, api_task_id=task_id)


@router.get("", response_model=TaskListResponse)
async def list_tasks(
    session: AsyncSession = Depends(get_db),
    task_type: Optional[TaskType] = Query(None),
    status: Optional[TaskStatus] = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> TaskListResponse:
    """任务列表，支持按类型与状态过滤，按创建时间降序。"""
    stmt = select(AgentTask)
    if task_type is not None:
        stmt = stmt.where(AgentTask.task_type == task_type)
    if status is not None:
        stmt = stmt.where(AgentTask.status == status)
    stmt = stmt.order_by(AgentTask.created_at.desc()).limit(limit)
    result = await session.execute(stmt)
    rows = list(result.scalars().all())
    return TaskListResponse(items=[_task_to_out(t) for t in rows])


@router.post("/search", response_model=SearchTaskQueuedResponse)
async def create_search_task(
    body: SearchTaskCreateBody,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> SearchTaskQueuedResponse:
    """创建检索任务并入队后台执行（Orchestrator 全流水线）。"""
    task_id = str(uuid.uuid4())
    task = AgentTask(
        id=task_id,
        task_type=TaskType.search,
        status=TaskStatus.pending,
        input_data={
            "query": body.query,
            "sources": body.sources,
            "max_results": body.max_results,
        },
        output_data=None,
        related_paper_id=None,
    )
    session.add(task)
    await session.commit()
    background_tasks.add_task(_background_search, task_id)
    return SearchTaskQueuedResponse(task_id=task_id, status="pending")


@router.post("/vectorize/{paper_id}", response_model=VectorizeTaskQueuedResponse)
async def create_vectorize_task(
    paper_id: str,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> VectorizeTaskQueuedResponse:
    """手动触发单篇向量化任务（管理员用途）。"""
    task_id = str(uuid.uuid4())
    task = AgentTask(
        id=task_id,
        task_type=TaskType.vectorize,
        status=TaskStatus.pending,
        input_data={"paper_id": paper_id, "manual": True},
        output_data=None,
        related_paper_id=paper_id,
    )
    session.add(task)
    await session.commit()
    background_tasks.add_task(_background_vectorize, task_id, paper_id)
    return VectorizeTaskQueuedResponse(task_id=task_id, status="pending")


@router.get("/{task_id}", response_model=TaskDetailOut)
async def get_task(
    task_id: str,
    session: AsyncSession = Depends(get_db),
) -> TaskDetailOut:
    """任务详情（含 input/output JSON）。"""
    result = await session.execute(select(AgentTask).where(AgentTask.id == task_id))
    task = result.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _task_to_detail(task)
