# VectorizeAgent：读取预处理 JSON，批量 embed 并写入 Qdrant，最后标记 vectorized。
from __future__ import annotations

import json

from sqlalchemy import select

from app.agents.base import BaseAgent
from app.config import get_settings
from app.models.paper import Paper, PaperStatus
from app.providers import get_embed_provider
from app.rag.vector_store import VectorStore
from app.utils.file_manager import get_to_vectorize_path


class VectorizeAgent(BaseAgent):
    name = "vectorize"

    async def run(self, input: dict) -> dict:
        paper_id = str(input["paper_id"])
        r = await self.db.execute(select(Paper).where(Paper.id == paper_id))
        paper = r.scalar_one_or_none()
        if paper is None:
            raise ValueError(f"Paper 不存在: {paper_id}")

        chunk_file = get_to_vectorize_path(paper_id) / "chunks.json"
        if not chunk_file.is_file():
            raise FileNotFoundError(f"未找到预处理文件: {chunk_file}")

        raw = json.loads(chunk_file.read_text(encoding="utf-8"))
        chunks: list[dict] = list(raw.get("chunks") or [])
        if not chunks:
            raise RuntimeError("chunks 为空，无法向量化")

        try:
            embedder = get_embed_provider()
        except Exception as e:
            raise RuntimeError("Embedding 供应商未配置，无法向量化") from e

        # 上下文化分块：嵌入用文本前置论文标题（payload 仍存原文，见 store.upsert）。
        settings_now = get_settings()
        contextual = bool(getattr(settings_now, "RAG_CONTEXTUAL_CHUNKS", False))
        if contextual:
            from app.rag.contextual import contextual_embed_text

        all_vectors: list[list[float]] = []
        for i in range(0, len(chunks), 32):
            batch = chunks[i : i + 32]
            if contextual:
                texts = [contextual_embed_text(paper.title, str(c.get("text", ""))) for c in batch]
            else:
                texts = [str(c.get("text", "")) for c in batch]
            vecs = await embedder.embed(texts)
            all_vectors.extend(vecs)

        store = VectorStore()
        try:
            await store.upsert(paper_id, chunks, all_vectors)
        except Exception as e:
            raise RuntimeError(
                f"写入 Qdrant 失败（请确认 Qdrant 已启动，URL={get_settings().QDRANT_URL}）：{e}"
            ) from e
        finally:
            await store.close()

        try:
            chunk_file.unlink(missing_ok=True)
        except OSError:
            pass

        # 记录这批向量是用哪个 (provider, model) 写入的，以便后续切换 embed 时识别"过期"论文
        settings = get_settings()
        paper.embed_provider = (settings.EMBED_PROVIDER or "").strip().lower() or None
        paper.embed_model = (settings.EMBED_MODEL or "").strip() or None
        paper.status = PaperStatus.vectorized
        await self.db.commit()

        return {"paper_id": paper_id, "vectors_written": len(all_vectors)}
