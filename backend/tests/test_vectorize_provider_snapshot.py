from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.agents.vectorize_agent import VectorizeAgent
from app.models.paper import Paper, PaperStatus


def _settings(*, provider: str, model: str, contextual: bool, base: str = "chunks"):
    return SimpleNamespace(
        EMBED_PROVIDER=provider,
        EMBED_MODEL=model,
        RAG_CONTEXTUAL_CHUNKS=contextual,
        QDRANT_COLLECTION=base,
        QDRANT_URL="http://qdrant.test:6333",
    )


@pytest.mark.asyncio
async def test_vectorize_freezes_provider_collection_and_metadata(
    db_session, tmp_path, monkeypatch
):
    paper = Paper(
        id="paper-1",
        title="Snapshot paper",
        status=PaperStatus.pending_vectorize,
    )
    db_session.add(paper)
    await db_session.commit()

    chunks = [{"id": str(i), "text": f"chunk {i}", "page": 1} for i in range(40)]
    (tmp_path / "chunks.json").write_text(
        json.dumps({"chunks": chunks}), encoding="utf-8"
    )
    monkeypatch.setattr(
        "app.agents.vectorize_agent.get_to_vectorize_path", lambda _paper_id: tmp_path
    )

    current = {
        "settings": _settings(
            provider="old-provider", model="old-model", contextual=False
        )
    }
    monkeypatch.setattr(
        "app.agents.vectorize_agent.get_settings", lambda: current["settings"]
    )

    class FakeEmbedder:
        def __init__(self):
            self.calls = 0

        async def embed(self, texts):
            self.calls += 1
            if self.calls == 1:
                current["settings"] = _settings(
                    provider="new-provider", model="new-model", contextual=True
                )
            return [[float(self.calls), 0.0] for _ in texts]

    embedder = FakeEmbedder()
    monkeypatch.setattr(
        "app.agents.vectorize_agent.get_embed_provider", lambda: embedder
    )

    stores = []

    class FakeStore:
        def __init__(self, collection=None):
            self.collection = collection
            self.upserted = None
            self.closed = False
            stores.append(self)

        async def upsert(self, paper_id, written_chunks, vectors):
            self.upserted = (paper_id, written_chunks, vectors)

        async def close(self):
            self.closed = True

    monkeypatch.setattr("app.agents.vectorize_agent.VectorStore", FakeStore)

    result = await VectorizeAgent(db_session).run({"paper_id": paper.id})

    await db_session.refresh(paper)
    assert result == {"paper_id": paper.id, "vectors_written": 40}
    assert embedder.calls == 2
    assert len(stores) == 1
    assert stores[0].collection == "chunks_old-provider_old-model"
    assert stores[0].upserted is not None
    assert stores[0].closed is True
    assert paper.embed_provider == "old-provider"
    assert paper.embed_model == "old-model"
    assert paper.embed_collection == "chunks_old-provider_old-model"
    assert paper.status == PaperStatus.vectorized


@pytest.mark.asyncio
async def test_vectorize_does_not_mark_paper_when_qdrant_write_fails(
    db_session, tmp_path, monkeypatch
):
    paper = Paper(
        id="paper-2",
        title="Failed paper",
        status=PaperStatus.pending_vectorize,
    )
    db_session.add(paper)
    await db_session.commit()

    (tmp_path / "chunks.json").write_text(
        json.dumps({"chunks": [{"id": "1", "text": "chunk", "page": 1}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.agents.vectorize_agent.get_to_vectorize_path", lambda _paper_id: tmp_path
    )
    monkeypatch.setattr(
        "app.agents.vectorize_agent.get_settings",
        lambda: _settings(provider="provider", model="model", contextual=False),
    )

    class FakeEmbedder:
        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(
        "app.agents.vectorize_agent.get_embed_provider", lambda: FakeEmbedder()
    )

    store = SimpleNamespace(closed=False)

    class FailingStore:
        def __init__(self, collection=None):
            store.collection = collection

        async def upsert(self, paper_id, chunks, vectors):
            raise OSError("qdrant unavailable")

        async def close(self):
            store.closed = True

    monkeypatch.setattr("app.agents.vectorize_agent.VectorStore", FailingStore)

    with pytest.raises(RuntimeError, match="写入 Qdrant 失败"):
        await VectorizeAgent(db_session).run({"paper_id": paper.id})

    await db_session.refresh(paper)
    assert store.collection == "chunks_provider_model"
    assert store.closed is True
    assert paper.embed_provider is None
    assert paper.embed_model is None
    assert paper.embed_collection is None
    assert paper.status == PaperStatus.pending_vectorize
    assert (tmp_path / "chunks.json").exists()
