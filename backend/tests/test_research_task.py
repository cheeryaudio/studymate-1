"""「会话升格为研究任务」的行为测试。

产品意图钉在这里：会话必须**产生了产物**才升格，闲聊不升格——否则会造出一堆
空任务，比不做还糟。
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models.conversation import Conversation
from app.models.paper import Paper, PaperStatus
from app.models.workspace import Workspace, WorkspacePaper
from app.services.research_task import (
    attach_papers_to_conversation_task,
    ensure_workspace_for_conversation,
    get_workspace_for_conversation,
    summarize_task,
)

pytestmark = pytest.mark.asyncio


async def _conv(db_session, title="抗菌肽结构解析") -> Conversation:
    conv = Conversation(title=title)
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)
    return conv


async def _paper(db_session, title: str) -> Paper:
    p = Paper(title=title, status=PaperStatus.found)
    db_session.add(p)
    await db_session.commit()
    await db_session.refresh(p)
    return p


async def test_no_task_until_something_happens(db_session) -> None:
    conv = await _conv(db_session)
    assert await get_workspace_for_conversation(db_session, conv.id) is None


async def test_promotion_is_idempotent(db_session) -> None:
    conv = await _conv(db_session)
    a = await ensure_workspace_for_conversation(db_session, conv.id)
    b = await ensure_workspace_for_conversation(db_session, conv.id)
    assert a is not None and b is not None
    assert a.id == b.id, "重复升格必须复用同一个任务，否则会话会分裂出多个任务"
    count = (
        await db_session.execute(select(func.count()).select_from(Workspace))
    ).scalar_one()
    assert count == 1


async def test_task_takes_its_name_from_the_conversation(db_session) -> None:
    conv = await _conv(db_session, title="乳酸菌细菌素筛选")
    ws = await ensure_workspace_for_conversation(db_session, conv.id)
    assert ws is not None
    assert ws.name == "乳酸菌细菌素筛选"


async def test_attaching_papers_creates_task_and_links(db_session) -> None:
    conv = await _conv(db_session)
    p1 = await _paper(db_session, "Bacteriocin A")
    p2 = await _paper(db_session, "Bacteriocin B")

    added = await attach_papers_to_conversation_task(
        db_session, conv.id, [p1.id, p2.id]
    )
    assert added == 2

    ws = await get_workspace_for_conversation(db_session, conv.id)
    assert ws is not None, "挂论文时应自动升格"
    links = (
        (
            await db_session.execute(
                select(WorkspacePaper.paper_id).where(
                    WorkspacePaper.workspace_id == ws.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert set(links) == {p1.id, p2.id}


async def test_attach_is_idempotent_and_skips_missing_papers(db_session) -> None:
    conv = await _conv(db_session)
    p1 = await _paper(db_session, "Bacteriocin A")

    first = await attach_papers_to_conversation_task(db_session, conv.id, [p1.id])
    # 重复挂 + 混入一个不存在的 id（下载失败被清理的情况）
    second = await attach_papers_to_conversation_task(
        db_session, conv.id, [p1.id, "ghost-paper-id"]
    )
    assert (first, second) == (1, 0), "重复挂载不应产生重复行，幽灵 id 不应炸 FK"


async def test_unknown_conversation_returns_none(db_session) -> None:
    assert await ensure_workspace_for_conversation(db_session, "nope") is None
    assert await attach_papers_to_conversation_task(db_session, "nope", ["x"]) == 0


async def test_summary_counts(db_session) -> None:
    conv = await _conv(db_session)
    p1 = await _paper(db_session, "P1")
    await attach_papers_to_conversation_task(db_session, conv.id, [p1.id])
    ws = await get_workspace_for_conversation(db_session, conv.id)
    assert ws is not None
    summary = await summarize_task(db_session, ws)
    assert summary["paper_count"] == 1
    assert summary["document_count"] == 0
    assert summary["name"] == conv.title
