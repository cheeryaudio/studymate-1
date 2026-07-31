# 文献删除工具回归（不连 Qdrant）。
from __future__ import annotations

import pytest
from fastapi import BackgroundTasks

from app.agents.agent_executor import AgentContext, execute_tool
from app.models.paper import Paper, PaperStatus


class _FakeVectorStore:
    collections: list[str | None] = []

    def __init__(self, collection: str | None = None) -> None:
        self.collection = collection
        self.collections.append(collection)

    async def delete_by_paper_id(self, paper_id: str) -> None:
        return None

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_delete_paper_requires_confirmation(db_session) -> None:
    paper = Paper(id="paper-del-1", title="To Delete", status=PaperStatus.downloaded)
    db_session.add(paper)
    await db_session.commit()

    ctx = AgentContext(
        session=db_session,
        conversation_id="conv-1",
        assistant_message_id="msg-1",
        user_message="删除这篇",
        literature_sources=["arxiv"],
        background_tasks=BackgroundTasks(),
    )
    result = await execute_tool(
        ctx, "delete_paper", {"paper_id": "paper-del-1", "confirmed": False}
    )
    assert result.ok is False
    assert "确认" in result.summary

    still = await db_session.get(Paper, "paper-del-1")
    assert still is not None


@pytest.mark.asyncio
async def test_delete_paper_removes_record(db_session, monkeypatch) -> None:
    _FakeVectorStore.collections.clear()
    paper = Paper(
        id="paper-del-2",
        title="Gone",
        status=PaperStatus.vectorized,
        embed_provider="old-provider",
        embed_model="old-model",
        embed_collection="custom-base_old-provider_old-model_ctx",
    )
    db_session.add(paper)
    await db_session.commit()

    monkeypatch.setattr("app.utils.paper_delete.VectorStore", _FakeVectorStore)

    ctx = AgentContext(
        session=db_session,
        conversation_id="conv-1",
        assistant_message_id="msg-1",
        user_message="确认删除",
        literature_sources=["arxiv"],
        background_tasks=BackgroundTasks(),
    )
    result = await execute_tool(
        ctx, "delete_paper", {"paper_id": "paper-del-2", "confirmed": True}
    )
    assert result.ok is True
    assert "Gone" in result.summary

    gone = await db_session.get(Paper, "paper-del-2")
    assert gone is None
    assert _FakeVectorStore.collections == ["custom-base_old-provider_old-model_ctx"]
