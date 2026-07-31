"""把「一次性对话」升格成「研究任务」。

产品背景（来自生产库真实数据）：318 个会话 / 345 条用户消息 = **每会话 1.08 轮**，
84% 的会话问一句就走。同时 paper_artifacts=3、extraction_tables=1、analysis_runs=2、
annotations=0——P1/P2 造的功能几乎无人使用。

这两件事是同一个问题：**系统里没有任何东西会跨轮累积**。每次对话都是从零开始的
一次性查询，下载的论文散落进全库，产出的草稿留在会话工作区里再也找不到，
而所有"深加工"功能都要求用户先离开对话、去别的页面、手动建主题/工作区。

`workspaces` 这张表本来就是为「一个工作区 = 一个研究任务」设计的，但它需要用户
**主动创建**——于是 13 行数据，等于没有。这里的改法是把它变成自动的：
对话一旦产生了真实产物（下载了论文 / 建了任务清单），就自动成为一个研究任务，
后续这轮对话里的所有论文都自动挂进去。

关键约束：**不要为闲聊建任务**。只有产生了产物才升格，否则会造出一堆空任务，
比没有更糟。
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation
from app.models.paper import Paper
from app.models.workspace import Workspace, WorkspacePaper
from app.utils.logger import get_logger

logger = get_logger(__name__)

#: 自动建任务时的名字上限（取自会话标题）
_NAME_MAX = 60


async def get_workspace_for_conversation(
    session: AsyncSession, conversation_id: str
) -> Workspace | None:
    row = await session.execute(
        select(Workspace).where(Workspace.chat_conversation_id == conversation_id)
    )
    return row.scalars().first()


async def ensure_workspace_for_conversation(
    session: AsyncSession,
    conversation_id: str,
    *,
    fallback_name: str = "",
    research_question: str = "",
    commit: bool = True,
) -> Workspace | None:
    """会话产生了真实产物时，把它升格成研究任务（幂等）。

    返回该会话对应的 workspace；conversation 不存在时返回 None。
    """
    existing = await get_workspace_for_conversation(session, conversation_id)
    if existing is not None:
        return existing

    conv = await session.get(Conversation, conversation_id)
    if conv is None:
        return None

    name = (conv.title or fallback_name or "").strip() or "未命名研究任务"
    ws = Workspace(
        name=name[:_NAME_MAX],
        description="",
        research_question=(research_question or "").strip()[:500],
        chat_conversation_id=conversation_id,
    )
    session.add(ws)
    if commit:
        await session.commit()
        await session.refresh(ws)
    else:
        await session.flush()
    logger.info(
        "[research_task] 会话 %s 升格为研究任务 %s（%s）", conversation_id, ws.id, name
    )
    return ws


async def attach_papers_to_conversation_task(
    session: AsyncSession,
    conversation_id: str,
    paper_ids: list[str],
    *,
    role: str = "reference",
    commit: bool = True,
) -> int:
    """把这轮对话里拿到的论文挂到该会话的研究任务下。

    这是"会话会累积"的核心：以前论文下载完只是散进全库，用户下次回来
    完全看不出它们属于哪一次研究。返回新挂上的条数。
    """
    ids = [p for p in dict.fromkeys(paper_ids) if p]
    if not ids:
        return 0

    ws = await ensure_workspace_for_conversation(session, conversation_id, commit=False)
    if ws is None:
        return 0

    already = set(
        (
            await session.execute(
                select(WorkspacePaper.paper_id).where(
                    WorkspacePaper.workspace_id == ws.id,
                    WorkspacePaper.paper_id.in_(ids),
                )
            )
        )
        .scalars()
        .all()
    )
    # 论文可能在挂载前就被删了（下载失败清理），过滤掉不存在的，避免 FK 报错
    existing_papers = set(
        (await session.execute(select(Paper.id).where(Paper.id.in_(ids))))
        .scalars()
        .all()
    )

    added = 0
    for pid in ids:
        if pid in already or pid not in existing_papers:
            continue
        session.add(
            WorkspacePaper(workspace_id=ws.id, paper_id=pid, role=role, note="")
        )
        added += 1

    if added and commit:
        await session.commit()
    elif added:
        await session.flush()
    if added:
        logger.info(
            "[research_task] 会话 %s 的研究任务 %s 新挂 %s 篇论文",
            conversation_id,
            ws.id,
            added,
        )
    return added


async def summarize_task(session: AsyncSession, ws: Workspace) -> dict:
    """研究任务的轻量摘要，给对话页顶部那条任务栏用（一次查询拿计数）。"""
    from app.models.document import Document
    from app.models.media_asset import MediaAsset

    paper_count = (
        await session.execute(
            select(func.count())
            .select_from(WorkspacePaper)
            .where(WorkspacePaper.workspace_id == ws.id)
        )
    ).scalar_one()
    doc_count = (
        await session.execute(
            select(func.count())
            .select_from(Document)
            .where(Document.workspace_id == ws.id)
        )
    ).scalar_one()
    media_count = (
        await session.execute(
            select(func.count())
            .select_from(MediaAsset)
            .where(MediaAsset.workspace_id == ws.id)
        )
    ).scalar_one()

    return {
        "id": ws.id,
        "name": ws.name,
        "research_question": ws.research_question or "",
        "paper_count": int(paper_count or 0),
        "document_count": int(doc_count or 0),
        "media_count": int(media_count or 0),
        "updated_at": ws.updated_at.isoformat() if ws.updated_at else None,
    }
