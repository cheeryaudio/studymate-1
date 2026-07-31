from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import worker
from app.providers import active_llm
from app.providers.registry import get_embed_provider


def _settings(model: str):
    return SimpleNamespace(
        EMBED_PROVIDER="openai",
        EMBED_CONNECTION_MODE="official_api",
        EMBED_BASE_URL="",
        EMBED_API_KEY="secret",
        EMBED_MODEL=model,
        EMBED_MAX_CONCURRENCY=3,
        RAG_CONTEXTUAL_CHUNKS=False,
        QDRANT_COLLECTION="paper_chunks",
        QDRANT_URL="http://qdrant:6333",
    )


@pytest.mark.asyncio
async def test_worker_refresh_clears_embed_cache_when_env_signature_changes(
    monkeypatch,
):
    old = _settings("old-model")
    new = _settings("new-model")
    cleared = []
    llm_refreshes = []

    monkeypatch.setattr(worker, "get_settings", lambda: old)
    monkeypatch.setattr(worker, "reload_settings", lambda: new)
    monkeypatch.setattr(get_embed_provider, "cache_clear", lambda: cleared.append(True))

    async def fake_load_active_llm_from_db():
        llm_refreshes.append(True)

    monkeypatch.setattr(
        active_llm, "load_active_llm_from_db", fake_load_active_llm_from_db
    )

    await worker._refresh_runtime_providers()

    assert cleared == [True]
    assert llm_refreshes == [True]
