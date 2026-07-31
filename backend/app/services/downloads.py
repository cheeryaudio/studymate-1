"""下载任务领域服务。

`queue_download_task` 原本住在 `app/api/tasks.py`，却被 agent_executor（2 处）、
候选批次服务共用——每个调用点都得 `from app.api.tasks import ...`，把 HTTP 层
变成了领域逻辑的宿主。搬到这里后依赖方向恢复正常。

行为一处未改：仍然抛 HTTPException（调用方多在请求路径上，且 agent 侧已经
按 HTTPException 处理这些 409/400）。等 agent 侧改成领域异常再统一收口。
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.rag.paper_identity import find_existing_paper
from app.utils.logger import get_logger

logger = get_logger(__name__)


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
