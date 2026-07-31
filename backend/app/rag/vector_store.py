# Qdrant 向量存储：集合管理、批量 upsert 与过滤检索。
from __future__ import annotations

import uuid

from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models as qm

from app.config import get_settings
from app.utils.logger import get_logger

logger = get_logger(__name__)


class VectorStore:
    def __init__(self, collection: str | None = None) -> None:
        s = get_settings()
        self._client = AsyncQdrantClient(url=s.QDRANT_URL)
        if collection is not None:
            self.collection = collection
        else:
            # 按当前 embed (provider, model) 自动派生；未配置则退回旧默认名
            from app.rag.collection_names import current_chunks_collection

            self.collection = current_chunks_collection()

    async def ensure_collection(self, vector_size: int) -> None:
        cols = await self._client.get_collections()
        names = {c.name for c in cols.collections}
        if self.collection in names:
            return
        await self._client.create_collection(
            collection_name=self.collection,
            vectors_config=qm.VectorParams(
                size=vector_size, distance=qm.Distance.COSINE
            ),
        )
        logger.info("已创建 Qdrant collection: %s", self.collection)

    async def upsert(
        self,
        paper_id: str,
        chunks: list[dict],
        vectors: list[list[float]],
    ) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks 与 vectors 长度不一致")
        points: list[qm.PointStruct] = []
        for ch, vec in zip(chunks, vectors):
            cid = str(ch.get("id", ""))
            uid = uuid.uuid5(uuid.NAMESPACE_URL, f"{paper_id}:{cid}")
            points.append(
                qm.PointStruct(
                    id=str(uid),
                    vector=vec,
                    payload={
                        "paper_id": paper_id,
                        "chunk_id": cid,
                        "text": ch.get("text", ""),
                        "page": ch.get("page", 0),
                    },
                )
            )
        if not points:
            return
        await self.ensure_collection(len(vectors[0]))
        await self._client.upsert(collection_name=self.collection, points=points)

    async def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        filter_paper_ids: list[str] | None = None,
    ) -> list[dict]:
        flt: qm.Filter | None = None
        if filter_paper_ids:
            flt = qm.Filter(
                must=[
                    qm.FieldCondition(
                        key="paper_id",
                        match=qm.MatchAny(any=filter_paper_ids),
                    )
                ]
            )
        # qdrant-client >=1.10 deprecated .search()；用 .query_points() 替代。
        resp = await self._client.query_points(
            collection_name=self.collection,
            query=query_vector,
            limit=top_k,
            query_filter=flt,
        )
        hits = resp.points
        out: list[dict] = []
        for h in hits:
            pl = h.payload or {}
            out.append(
                {
                    "text": str(pl.get("text", "")),
                    "paper_id": str(pl.get("paper_id", "")),
                    "chunk_id": str(pl.get("chunk_id", "")),
                    "page": pl.get("page"),  # 供引用溯源在阅读器定位高亮（可能为 None）
                    "score": float(h.score),
                }
            )
        return out

    async def delete_by_paper_id(self, paper_id: str) -> None:
        """删除某篇文献在向量库中的全部分块。"""
        pid = paper_id.strip()
        if not pid:
            return
        cols = await self._client.get_collections()
        names = {c.name for c in cols.collections}
        if self.collection not in names:
            return
        await self._client.delete(
            collection_name=self.collection,
            points_selector=qm.FilterSelector(
                filter=qm.Filter(
                    must=[
                        qm.FieldCondition(
                            key="paper_id",
                            match=qm.MatchValue(value=pid),
                        )
                    ]
                )
            ),
        )

    async def close(self) -> None:
        await self._client.close()
