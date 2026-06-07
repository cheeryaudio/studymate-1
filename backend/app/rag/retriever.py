# Retriever：embed 查询 → 向量召回 → 可选 rerank → 格式化上下文。
from __future__ import annotations

from dataclasses import dataclass, field

from app.config import get_settings
from app.providers import get_embed_provider, get_rerank_provider
from app.rag.vector_store import VectorStore
from app.utils.logger import get_logger

logger = get_logger(__name__)


def _select_with_cap(ranked: list[dict], top_k: int, cap: int) -> list[dict]:
    """从已排序候选里选 top_k；cap>0 时限制单篇论文最多贡献 cap 个 chunk，
    让更多不同论文进入结果（多样性约束）。cap<=0 则等价于直接取前 top_k。"""
    if cap <= 0:
        return ranked[:top_k]
    out: list[dict] = []
    per_paper: dict[str, int] = {}
    overflow: list[dict] = []
    for r in ranked:
        pid = r.get("paper_id", "")
        if per_paper.get(pid, 0) < cap:
            out.append(r)
            per_paper[pid] = per_paper.get(pid, 0) + 1
            if len(out) >= top_k:
                return out
        else:
            overflow.append(r)
    # 不同论文不够填满 top_k 时，用超额 chunk 按原排序回填
    for r in overflow:
        if len(out) >= top_k:
            break
        out.append(r)
    return out[:top_k]


@dataclass
class RetrieveReport:
    chunks: list[dict] = field(default_factory=list)
    embed_ok: bool = True
    search_ok: bool = True
    rerank_ok: bool = True
    error: str | None = None


class Retriever:
    def __init__(self, store: VectorStore | None = None) -> None:
        self._injected_store = store

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        filter_paper_ids: list[str] | None = None,
        min_score: float | None = None,
    ) -> list[dict]:
        report = await self.retrieve_report(
            query, top_k=top_k, filter_paper_ids=filter_paper_ids, min_score=min_score
        )
        return report.chunks

    async def retrieve_report(
        self,
        query: str,
        top_k: int = 10,
        filter_paper_ids: list[str] | None = None,
        min_score: float | None = None,
    ) -> RetrieveReport:
        """检索 + 应用最低分门槛：过滤掉低于阈值的不相关片段，避免域外问题把
        0.0x 分的垃圾上下文喂给 LLM 引发幻觉。设 0 关闭过滤。

        min_score：显式覆盖门槛（用于已限定单篇的抽取等场景——此时召回域很窄，
        不需要 chat 那套防域外幻觉的高门槛）；为 None 时用全局 RAG_MIN_SCORE。
        """
        report = await self._retrieve_report_inner(
            query, top_k=top_k, filter_paper_ids=filter_paper_ids
        )
        if min_score is not None:
            floor = float(min_score)
        else:
            floor = float(getattr(get_settings(), "RAG_MIN_SCORE", 0.0) or 0.0)
        if floor > 0 and report.chunks:
            kept = [c for c in report.chunks if float(c.get("score", 0.0)) >= floor]
            dropped = len(report.chunks) - len(kept)
            if dropped:
                logger.info(
                    "[rag] 分数门槛(%.2f)过滤掉 %d/%d 个低相关片段 query=%r",
                    floor,
                    dropped,
                    len(report.chunks),
                    query[:60],
                )
            report.chunks = kept
        return report

    async def _retrieve_report_inner(
        self,
        query: str,
        top_k: int = 10,
        filter_paper_ids: list[str] | None = None,
    ) -> RetrieveReport:
        """
        返回 list[dict]，每项含 text, paper_id, score。
        score 为重排分数（若 rerank 可用），否则为向量检索相似度。
        """
        own_store = self._injected_store is None
        store = self._injected_store or VectorStore()
        report = RetrieveReport()
        try:
            try:
                embedder = get_embed_provider()
                qvec = await embedder.embed_one(query)
            except Exception as e:
                report.embed_ok = False
                report.error = f"Embedding 不可用: {e}"
                logger.warning("[rag] embed failed: %s", e)
                return report

            settings = get_settings()
            mult = max(1, int(getattr(settings, "RAG_RECALL_MULTIPLIER", 3)))
            recall = max(top_k * mult, top_k)
            try:
                results = await store.search(
                    qvec, top_k=recall, filter_paper_ids=filter_paper_ids
                )
            except Exception as e:
                report.search_ok = False
                report.error = f"Qdrant 检索失败: {e}"
                logger.warning("[rag] qdrant search failed: %s", e)
                return report

            if not results:
                return report

            cap = max(0, int(getattr(settings, "RAG_MAX_CHUNKS_PER_PAPER", 0)))

            if not settings.RAG_USE_RERANK:
                report.rerank_ok = False
                ranked = [
                    {
                        "text": str(r.get("text", "")),
                        "paper_id": str(r.get("paper_id", "")),
                        "page": r.get("page"),
                        "score": float(r.get("score", 0.0)),
                        "source_type": "vector",
                    }
                    for r in results
                ]
                report.chunks = _select_with_cap(ranked, top_k, cap)
                return report

            texts = [r["text"] for r in results]
            try:
                reranker = get_rerank_provider()
                # 精排整个候选池（而非只 top_k），便于后续做单篇配额时仍能填满 top_k
                order = await reranker.rerank(query, texts, len(results))
                ranked: list[dict] = []
                seen: set[int] = set()
                for idx, rscore in order:
                    if 0 <= idx < len(results) and idx not in seen:
                        seen.add(idx)
                        base = results[idx]
                        ranked.append(
                            {
                                "text": str(base.get("text", "")),
                                "paper_id": str(base.get("paper_id", "")),
                                "page": base.get("page"),
                                "score": float(rscore),
                                "source_type": "vector",
                            }
                        )
                report.chunks = _select_with_cap(ranked, top_k, cap)
                return report
            except Exception as e:
                report.rerank_ok = False
                logger.warning("[rag] rerank failed, using vector scores: %s", e)
                ranked = [
                    {
                        "text": str(r.get("text", "")),
                        "paper_id": str(r.get("paper_id", "")),
                        "page": r.get("page"),
                        "score": float(r.get("score", 0.0)),
                        "source_type": "vector",
                    }
                    for r in results
                ]
                report.chunks = _select_with_cap(ranked, top_k, cap)
                return report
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

