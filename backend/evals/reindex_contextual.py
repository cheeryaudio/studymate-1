# 把现役集合的 chunk 重嵌入成「上下文化」版本写入 <source>_ctx 新集合（不动 baseline）。
# 复用现有 chunk 原文(从 Qdrant payload 取，免 PDF 重抽)，仅嵌入用文本前置论文标题。
#
# 跑法：docker exec -i studymate-backend-1 python - < backend/evals/reindex_contextual.py
from __future__ import annotations

import asyncio
import logging

logging.disable(logging.INFO)

BATCH = 32


async def main() -> None:
    from qdrant_client import AsyncQdrantClient
    from sqlalchemy import select

    from app.config import get_settings
    from app.database import AsyncSessionLocal
    from app.models.paper import Paper
    from app.providers import get_embed_provider
    from app.rag.collection_names import chunks_collection_for
    from app.rag.contextual import contextual_embed_text
    from app.rag.vector_store import VectorStore
    from app.utils.retry import retry_async

    s = get_settings()
    # 源 = 非上下文化名（本进程 RAG_CONTEXTUAL_CHUNKS 默认 false）；目标 = 源 + _ctx
    source = chunks_collection_for(s.EMBED_PROVIDER, s.EMBED_MODEL)
    if source.endswith("_ctx"):
        print("当前已是 _ctx 集合，请在 RAG_CONTEXTUAL_CHUNKS 未开启时运行重嵌入。")
        return
    target = f"{source}_ctx"
    print(f"重嵌入：{source}  ->  {target}（上下文化：标题前置）")

    client = AsyncQdrantClient(url=s.QDRANT_URL)
    # 1) scroll 全部 chunk（只要 payload）
    points: list[dict] = []
    offset = None
    while True:
        recs, offset = await client.scroll(
            collection_name=source,
            limit=512,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for r in recs:
            pl = r.payload or {}
            points.append(
                {
                    "paper_id": str(pl.get("paper_id", "")),
                    "id": str(pl.get("chunk_id", "")),
                    "text": str(pl.get("text", "")),
                    "page": pl.get("page", 0),
                }
            )
        if offset is None:
            break
    await client.close()
    print(f"读取到 {len(points)} 个 chunk")

    # 2) 取标题
    async with AsyncSessionLocal() as session:
        rows = await session.execute(select(Paper.id, Paper.title))
        titles = {pid: (title or "") for pid, title in rows}

    # 3) 按 paper 分组，逐篇上下文化嵌入 + 写入目标集合
    by_paper: dict[str, list[dict]] = {}
    for p in points:
        by_paper.setdefault(p["paper_id"], []).append(p)

    embedder = get_embed_provider()
    store = VectorStore(collection=target)
    total_vecs = 0
    try:
        for idx, (pid, chunks) in enumerate(by_paper.items(), 1):
            title = titles.get(pid, "")
            vectors: list[list[float]] = []
            for i in range(0, len(chunks), BATCH):
                batch = chunks[i : i + BATCH]
                texts = [contextual_embed_text(title, c["text"]) for c in batch]
                # 网关有 QPM 限流：退避重试(尊重 Retry-After) + 批间限速
                vectors.extend(
                    await retry_async(
                        lambda t=texts: embedder.embed(t),
                        attempts=8,
                        base_delay=2.0,
                        max_delay=60.0,
                        label="reindex-embed",
                    )
                )
                await asyncio.sleep(0.8)
            await store.upsert(pid, chunks, vectors)
            total_vecs += len(vectors)
            if idx % 10 == 0 or idx == len(by_paper):
                print(f"  [{idx}/{len(by_paper)}] 累计写入 {total_vecs} 向量")
    finally:
        await store.close()
    print(f"完成：{len(by_paper)} 篇 / {total_vecs} 向量 -> {target}")


if __name__ == "__main__":
    asyncio.run(main())
