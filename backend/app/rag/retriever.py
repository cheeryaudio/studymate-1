# Retriever：embed 查询 → 向量召回 → 可选 rerank → 格式化上下文。
from __future__ import annotations

from app.providers import get_embed_provider, get_rerank_provider
from app.rag.vector_store import VectorStore


class Retriever:
    def __init__(self, store: VectorStore | None = None) -> None:
        self._injected_store = store

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        filter_paper_ids: list[str] | None = None,
    ) -> list[dict]:
        """
        返回 list[dict]，每项含 text, paper_id, score。
        score 为重排分数（若 rerank 可用），否则为向量检索相似度。
        """
        own_store = self._injected_store is None
        store = self._injected_store or VectorStore()
        try:
            try:
                embedder = get_embed_provider()
                qvec = await embedder.embed_one(query)
            except Exception:
                return []

            recall = max(top_k * 3, top_k)
            try:
                results = await store.search(
                    qvec, top_k=recall, filter_paper_ids=filter_paper_ids
                )
            except Exception:
                return []

            if not results:
                return []

            texts = [r["text"] for r in results]
            try:
                reranker = get_rerank_provider()
                order = await reranker.rerank(query, texts, top_k)
                ordered: list[dict] = []
                seen: set[int] = set()
                for idx, rscore in order:
                    if 0 <= idx < len(results) and idx not in seen:
                        seen.add(idx)
                        base = results[idx]
                        ordered.append(
                            {
                                "text": str(base.get("text", "")),
                                "paper_id": str(base.get("paper_id", "")),
                                "score": float(rscore),
                            }
                        )
                        if len(ordered) >= top_k:
                            break
                return ordered[:top_k]
            except Exception:
                out = []
                for r in results[:top_k]:
                    out.append(
                        {
                            "text": str(r.get("text", "")),
                            "paper_id": str(r.get("paper_id", "")),
                            "score": float(r.get("score", 0.0)),
                        }
                    )
                return out
        finally:
            if own_store:
                await store.close()

    async def retrieve_with_context(
        self, query: str, top_k: int = 6
    ) -> tuple[str, list[dict]]:
        """
        formatted_context:
        [1] {text}
        来源：paper_id={paper_id}

        Qdrant / 嵌入不可用等情况下返回 ('', [])，不抛异常。
        """
        try:
            rows = await self.retrieve(query, top_k=top_k)
        except Exception:
            return "", []
        if not rows:
            return "", []
        parts: list[str] = []
        for i, r in enumerate(rows):
            text = str(r.get("text", ""))
            pid = str(r.get("paper_id", ""))
            parts.append(f"[{i + 1}] {text}\n来源：paper_id={pid}")
        formatted = "\n\n".join(parts)
        normalized: list[dict] = []
        for r in rows:
            normalized.append(
                {
                    "text": str(r.get("text", "")),
                    "paper_id": str(r.get("paper_id", "")),
                    "score": float(r.get("score", 0.0)),
                }
            )
        return formatted, normalized
