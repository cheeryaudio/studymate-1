# Agent 任务：查询、详情、检索与向量化后台任务入队。

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from datetime import datetime, timezone

from app.agents.analyze_agent import AnalyzeAgent
from app.queue import enqueue_download, enqueue_graph_task, enqueue_vectorize_task
from app.agents.download_agent import DownloadAgent
from app.agents.orchestrator import Orchestrator
from app.agents.preprocess_agent import PreprocessAgent
from app.database import AsyncSessionLocal, get_db
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.rag.paper_identity import find_existing_paper
from app.schemas.tasks import (
    DeleteTaskResponse,
    PaperIdTaskBody,
    PaperTaskQueuedResponse,
    SearchTaskCreateBody,
    SearchTaskQueuedResponse,
    TaskDetailOut,
    TaskListResponse,
    TaskOut,
    TaskRetryResponse,
    VectorizeTaskQueuedResponse,
)
from app.utils.logger import get_logger

router = APIRouter()
logger = get_logger(__name__)


def _task_to_out(t: AgentTask) -> TaskOut:
    return TaskOut(
        id=t.id,
        task_type=t.task_type.value,
        status=t.status.value,
        input_data=t.input_data,
        output_data=t.output_data,
        error_message=t.error_message,
        retry_count=t.retry_count or 0,
        next_retry_at=t.next_retry_at,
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
        retry_count=t.retry_count or 0,
        next_retry_at=t.next_retry_at,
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


async def _background_download(task_id: str) -> None:
    async with AsyncSessionLocal() as session:
        t = await session.get(AgentTask, task_id)
        if t is None or not t.input_data:
            return
        pid = str(t.input_data.get("paper_id") or "")
        if not pid:
            return
        da = DownloadAgent(session)
        t2 = await session.get(AgentTask, task_id)
        if t2 is None:
            return
        try:
            await da.execute(t2)
        except Exception as e:
            logger.warning("[tasks] download task %s failed: %s", task_id, e)


async def queue_download_task(session: AsyncSession, paper: Paper) -> str:
    """创建单篇下载任务；调用方负责提交事务并调度后台执行。"""
    existing = await find_existing_paper(
        session,
        {"doi": paper.doi, "arxiv_id": paper.arxiv_id, "title": paper.title},
        exclude_paper_id=paper.id,
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail=f"库内已存在该文献：{existing.title or existing.id}（paper_id={existing.id}），不重复下载",
        )
    if paper.status == PaperStatus.downloading:
        raise HTTPException(status_code=409, detail="该文献已在下载中")
    if paper.status not in (PaperStatus.found, PaperStatus.rejected):
        raise HTTPException(
            status_code=400,
            detail=f"当前状态 {paper.status.value} 不可发起下载（需为 found 或 rejected）",
        )

    task_id = str(uuid.uuid4())
    task = AgentTask(
        id=task_id,
        task_type=TaskType.download,
        status=TaskStatus.pending,
        input_data={
            "paper_id": paper.id,
            "arxiv_id": paper.arxiv_id,
            "url": paper.url,
            "doi": paper.doi,
            "source": paper.source.value if paper.source else "arxiv",
        },
        output_data=None,
        related_paper_id=paper.id,
    )
    session.add(task)
    # flush 保证 INSERT 落库，否则 caller 用 task_id 去 UPDATE chat_paper_candidates.task_id
    # 时（外键引用 agent_tasks.id）SQLAlchemy 可能把 UPDATE 排在 INSERT 前 → FK 失败
    await session.flush()
    return task_id


async def _background_analyze(task_id: str) -> None:
    async with AsyncSessionLocal() as session:
        t = await session.get(AgentTask, task_id)
        if t is None or not t.input_data:
            return
        pid = str(t.input_data.get("paper_id") or "")
        if not pid:
            return
        paper = await session.get(Paper, pid)
        if paper is None:
            return
        paper.status = PaperStatus.analyzing
        paper.updated_at = datetime.now(timezone.utc)
        await session.commit()

        aa = AnalyzeAgent(session)
        t2 = await session.get(AgentTask, task_id)
        if t2 is None:
            return
        try:
            out = await aa.execute(t2)
            score = float(out.get("relevance_score", 0.0))
            paper3 = await session.get(Paper, pid)
            if paper3:
                paper3.status = (
                    PaperStatus.pending_review if score >= 0.6 else PaperStatus.rejected
                )
                paper3.updated_at = datetime.now(timezone.utc)
                await session.commit()

            # 分析通过的论文：让 agent 自动归类到一个 topic（找不到合适的就建新）。
            # 失败不阻断 — pending_review 状态本身保留，用户可手动归类。
            if score >= 0.6:
                try:
                    from app.agents.topic_classifier import (
                        apply_classification,
                        classify_paper,
                    )

                    cr = await classify_paper(session, pid, allow_new=True)
                    if cr is not None:
                        await apply_classification(
                            session, pid, cr, auto_create_new=True, source="auto"
                        )
                except Exception as e:
                    logger.warning(
                        "[tasks] auto_classify after analyze failed pid=%s: %s", pid, e
                    )
        except Exception as e:
            logger.warning("[tasks] analyze task %s failed: %s", task_id, e)
            paper4 = await session.get(Paper, pid)
            if paper4:
                paper4.status = PaperStatus.rejected
                paper4.updated_at = datetime.now(timezone.utc)
                await session.commit()


async def _background_preprocess(task_id: str) -> None:
    async with AsyncSessionLocal() as session:
        t = await session.get(AgentTask, task_id)
        if t is None or not t.input_data:
            return
        pid = str(t.input_data.get("paper_id") or "")
        if not pid:
            return
        pa = PreprocessAgent(session)
        t2 = await session.get(AgentTask, task_id)
        if t2 is None:
            return
        try:
            await pa.execute(t2)
        except Exception as e:
            logger.warning("[tasks] preprocess task %s failed: %s", task_id, e)
            paper = await session.get(Paper, pid)
            if paper:
                paper.status = PaperStatus.downloaded
                paper.updated_at = datetime.now(timezone.utc)
                await session.commit()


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
    """创建检索任务并入队后台执行（Orchestrator 全流水线）。优先在对话中使用 run_fulltext_search_pipeline。"""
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


@router.post("/download", response_model=PaperTaskQueuedResponse)
async def create_download_task(
    body: PaperIdTaskBody,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> PaperTaskQueuedResponse:
    """单篇下载 PDF 任务（DownloadAgent）。"""
    result = await session.execute(select(Paper).where(Paper.id == body.paper_id.strip()))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    task_id = await queue_download_task(session, paper)
    await session.commit()
    await enqueue_download(task_id)
    return PaperTaskQueuedResponse(task_id=task_id, status="pending")


@router.post("/analyze", response_model=PaperTaskQueuedResponse)
async def create_analyze_task(
    body: PaperIdTaskBody,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> PaperTaskQueuedResponse:
    """单篇分析任务（AnalyzeAgent）；完成后按 relevance_score 更新为 pending_review 或 rejected。"""
    result = await session.execute(select(Paper).where(Paper.id == body.paper_id.strip()))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    if paper.status != PaperStatus.downloaded:
        raise HTTPException(
            status_code=400,
            detail=f"当前状态 {paper.status.value} 不可发起分析（需为 downloaded）",
        )

    task_id = str(uuid.uuid4())
    task = AgentTask(
        id=task_id,
        task_type=TaskType.analyze,
        status=TaskStatus.pending,
        input_data={"paper_id": paper.id},
        output_data=None,
        related_paper_id=paper.id,
    )
    session.add(task)
    await session.commit()
    background_tasks.add_task(_background_analyze, task_id)
    return PaperTaskQueuedResponse(task_id=task_id, status="pending")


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
    await enqueue_vectorize_task(task_id, paper_id)
    return VectorizeTaskQueuedResponse(task_id=task_id, status="pending")


@router.post("/preprocess", response_model=PaperTaskQueuedResponse)
async def create_preprocess_task(
    body: PaperIdTaskBody,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> PaperTaskQueuedResponse:
    """手动触发单篇预处理任务（用于 preprocessing 卡住重试）。"""
    result = await session.execute(select(Paper).where(Paper.id == body.paper_id.strip()))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    if paper.status not in (
        PaperStatus.downloaded,
        PaperStatus.preprocessing,
        PaperStatus.pending_review,
    ):
        raise HTTPException(
            status_code=400,
            detail=f"当前状态 {paper.status.value} 不可发起预处理",
        )

    if paper.status != PaperStatus.preprocessing:
        paper.status = PaperStatus.preprocessing
        paper.updated_at = datetime.now(timezone.utc)

    task_id = str(uuid.uuid4())
    task = AgentTask(
        id=task_id,
        task_type=TaskType.preprocess,
        status=TaskStatus.pending,
        input_data={"paper_id": paper.id, "manual": True},
        output_data=None,
        related_paper_id=paper.id,
    )
    session.add(task)
    await session.commit()
    background_tasks.add_task(_background_preprocess, task_id)
    return PaperTaskQueuedResponse(task_id=task_id, status="pending")


@router.post("/{task_id}/retry", response_model=TaskRetryResponse)
async def retry_task(
    task_id: str,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> TaskRetryResponse:
    """将失败任务重置为 pending 并重新入队后台执行。"""
    task = await session.get(AgentTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status != TaskStatus.failed:
        raise HTTPException(
            status_code=400,
            detail=f"仅失败任务可重试，当前状态为 {task.status.value}",
        )

    task.status = TaskStatus.pending
    task.error_message = None
    task.output_data = None
    task.started_at = None
    task.finished_at = None
    await session.commit()

    inp = task.input_data or {}
    if task.task_type == TaskType.search:
        background_tasks.add_task(_background_search, task.id)
    elif task.task_type == TaskType.download:
        await enqueue_download(task.id)
    elif task.task_type == TaskType.analyze:
        background_tasks.add_task(_background_analyze, task.id)
    elif task.task_type == TaskType.preprocess:
        background_tasks.add_task(_background_preprocess, task.id)
    elif task.task_type == TaskType.vectorize:
        pid = str(inp.get("paper_id") or task.related_paper_id or "")
        if not pid:
            raise HTTPException(status_code=400, detail="向量化任务缺少 paper_id")
        await enqueue_vectorize_task(task.id, pid)
    elif task.task_type == TaskType.graph:
        from app.api.graph import _run_graph_task

        pid = str(inp.get("paper_id") or task.related_paper_id or "")
        if not pid:
            raise HTTPException(status_code=400, detail="图谱任务缺少 paper_id")
        await enqueue_graph_task(task.id, pid)
    else:
        raise HTTPException(status_code=400, detail="不支持重试的任务类型")

    return TaskRetryResponse(task_id=task.id)


@router.delete("/{task_id}", response_model=DeleteTaskResponse)
async def delete_task(
    task_id: str,
    session: AsyncSession = Depends(get_db),
) -> DeleteTaskResponse:
    """删除单条任务动态记录。"""
    task = await session.get(AgentTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    await session.delete(task)
    await session.commit()
    return DeleteTaskResponse(success=True)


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
