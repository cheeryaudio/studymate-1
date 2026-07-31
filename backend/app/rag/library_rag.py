# 文献库 RAG 问答：检索、元数据回退、提示组装与流式回答（chat / agent 共用）。
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.library_helpers import (
    enrich_rag_sources,
    extract_focus_paper_id,
    extract_library_search_topic,
    extract_rag_search_query,
    get_library_stats,
    load_paper_metadata_rows,
    order_rag_rows,
    rag_hint_message,
    search_papers_metadata,
)
from app.rag.rag_settings import clamp_rag_top_k
from app.rag.retriever import Retriever
from app.utils.logger import get_logger

logger = get_logger(__name__)


async def gather_library_rows(
    session: AsyncSession,
    message: str,
    *,
    top_k: int = 8,
    topic_id: str | None = None,
    strategy: str = "hybrid",
):
    """向量检索 + 元数据回退，返回 rows、是否元数据回退、库统计、检索报告、限定 paper_id。

    topic_id：限定只在某个 topic 下的论文检索；为 None 表示全库。
    strategy：
      - "vector"：纯向量检索（旧行为）
      - "graph"：只走图谱实体投票（无投票则返回空）
      - "hybrid"（默认）：先图谱投票收窄候选，再向量精排；图谱 0 命中时降级纯向量
    """
    stats = await get_library_stats(session)
    focus_paper_id = extract_focus_paper_id(message)
    search_query = extract_rag_search_query(message, focus_paper_id=focus_paper_id)
    search_topic = extract_library_search_topic(search_query)
    vector_query = (
        search_topic if search_topic != search_query.strip() else search_query
    )
    filter_ids = [focus_paper_id] if focus_paper_id else None

    # topic_id 过滤：拉这个 topic 下的所有 paper_id，与 focus_paper_id 取交集
    if topic_id:
        from app.models.topic import PaperTopic

        rs = await session.execute(
            select(PaperTopic.paper_id).where(PaperTopic.topic_id == topic_id)
        )
        topic_paper_ids = {row[0] for row in rs.all()}
        if not topic_paper_ids:
            # 主题里没论文，直接返回空
            return (
                [],
                False,
                stats,
                type(
                    "R",
                    (),
                    {
                        "chunks": [],
                        "embed_ok": True,
                        "search_ok": True,
                        "rerank_ok": False,
                        "error": None,
                    },
                )(),
                focus_paper_id,
            )
        if filter_ids:
            filter_ids = [pid for pid in filter_ids if pid in topic_paper_ids]
            if not filter_ids:
                return (
                    [],
                    False,
                    stats,
                    type(
                        "R",
                        (),
                        {
                            "chunks": [],
                            "embed_ok": True,
                            "search_ok": True,
                            "rerank_ok": False,
                            "error": None,
                        },
                    )(),
                    focus_paper_id,
                )
        else:
            filter_ids = sorted(topic_paper_ids)

    # GraphRAG：用图谱实体投票收窄候选论文
    graph_info: dict[str, object] = {"strategy": strategy, "used": False}
    if strategy in ("graph", "hybrid") and not focus_paper_id:
        try:
            from app.rag.graph_retriever import find_candidate_papers

            candidates = await find_candidate_papers(
                session, vector_query, top_k=max(top_k * 2, 8)
            )
            graph_info = {
                "strategy": strategy,
                "used": True,
                "extracted_terms": candidates.extracted_terms,
                "matched_entities": candidates.matched_entities,
                "voted_papers": [
                    {
                        "paper_id": v.paper_id,
                        "score": v.score,
                        "entities": v.matched_entities,
                    }
                    for v in candidates.votes
                ],
            }
            if candidates.paper_ids:
                # 与 topic_id / focus 过滤求交
                if filter_ids:
                    intersect = [
                        p for p in candidates.paper_ids if p in set(filter_ids)
                    ]
                    filter_ids = intersect if intersect else filter_ids
                else:
                    filter_ids = candidates.paper_ids
            elif strategy == "graph":
                # 严格图谱模式：0 命中即返空
                return (
                    [],
                    False,
                    stats,
                    type(
                        "R",
                        (),
                        {
                            "chunks": [],
                            "embed_ok": True,
                            "search_ok": True,
                            "rerank_ok": False,
                            "error": None,
                        },
                    )(),
                    focus_paper_id,
                )
            # hybrid 模式 + 0 命中：保持 filter_ids 不变，继续走纯向量
        except Exception as e:
            logger.warning(
                "[library_rag] graph strategy failed, fallback to vector: %s", e
            )
            graph_info["error"] = str(e)

    report = await Retriever().retrieve_report(
        vector_query,
        top_k=top_k,
        filter_paper_ids=filter_ids,
    )
    # 把 graph_info 挂到 report 上（report 是 dataclass-like，可加属性）
    try:
        report.graph_rag = graph_info
    except Exception:
        pass
    rows = list(report.chunks)
    used_fallback = False

    # 元数据 fallback 也用 topic 过滤
    if topic_id:
        scope_ids = list(filter_ids) if filter_ids else []
    else:
        scope_ids = [focus_paper_id] if focus_paper_id else None
    meta_query = search_query or message
    meta_rows = await search_papers_metadata(
        session, meta_query, limit=top_k, paper_ids=scope_ids
    )
    if meta_rows:
        seen_pids = {str(r.get("paper_id")) for r in rows}
        for m in meta_rows:
            pid = str(m.get("paper_id", ""))
            if pid and pid not in seen_pids:
                rows.append(m)
                seen_pids.add(pid)
        used_fallback = True
    elif not rows and focus_paper_id:
        fallback_rows = await load_paper_metadata_rows(session, [focus_paper_id])
        if fallback_rows:
            rows = fallback_rows
            used_fallback = True
    elif not rows:
        # 兜底二次检索也必须带 scope_ids，否则 topic_id 限定的查询在向量 0 命中时
        # 会漏检出主题外的论文（跨 topic 串数据）。
        meta_rows2 = await search_papers_metadata(
            session, message, limit=top_k, paper_ids=scope_ids
        )
        if meta_rows2:
            rows = meta_rows2
            used_fallback = True

    rows = order_rag_rows(rows, focus_paper_id)
    return rows, used_fallback, stats, report, focus_paper_id


def grade_retrieval(report, *, top_k_used: int) -> tuple[str, dict[str, Any]]:
    """对召回质量做确定性打分（不调 LLM），供 agent 决定是否改写重检。

    grade：
      - "strong"：命中足够且最高相关分高 → 直接作答
      - "partial"：有命中但偏少 / 分数中等 → 可补一次更聚焦检索
      - "weak"：有命中但相关分很低 → 应改写 query 或换 strategy 重检
      - "empty"：向量库 0 命中 → 必须改写 / 换策略；仍空则如实说库里没有

    分数尺度随 embed / rerank provider 变化，故同时返回原始 stats，让 agent（LLM）
    也能自行判断，不被单一阈值误导。这就是 agentic RAG 的「检索后自评」信号源——
    agent loop 读到 weak/empty 会自己改写 query 重新调 query_library_rag。
    """
    vec_chunks = [c for c in report.chunks if str(c.get("source_type", "")) == "vector"]
    scores = sorted((float(c.get("score", 0.0)) for c in vec_chunks), reverse=True)
    n = len(scores)
    top = scores[0] if scores else 0.0
    mean_top3 = round(sum(scores[:3]) / min(3, n), 4) if n else 0.0
    # 按「覆盖率」评分而非绝对分数：分数地板 RAG_MIN_SCORE 已在检索阶段滤掉低相关
    # 片段，到这里的 chunk 都算够相关，所以 grade 该看「召回够不够」。用绝对阈值不行——
    # 会被两件事同时废掉：① provider 分数量纲不同（cosine vs cohere/jina rerank 不可比）；
    # ② 地板预筛使 top 恒 ≥ 地板，任何低于地板的 weak/partial 阈值永不可达。
    # 原始分照样放进 score_stats，交给 agent（LLM）做绝对相关性的二次判断。
    want = max(1, top_k_used)
    ratio = n / want
    if n == 0:
        grade = "empty"
    elif n <= 1 or ratio < 0.34:
        grade = "weak"
    elif ratio < 0.67:
        grade = "partial"
    else:
        grade = "strong"
    return grade, {
        "vector_hits": n,
        "requested": want,
        "top_score": round(top, 4),
        "mean_top3": mean_top3,
    }


async def retrieve_library_sources(
    session: AsyncSession,
    message: str,
    *,
    top_k: int | None = None,
    topic_id: str | None = None,
    strategy: str = "hybrid",
) -> tuple[list[dict], dict[str, Any]]:
    """Agentic RAG 检索内核：只检索 + 评分，不生成 prose。

    返回 (sources, rag_meta)。rag_meta 含 grade（召回质量）+ score_stats，agent 据此
    决定 strong→直接作答 / partial→可补检 / weak|empty→改写 query 或换 strategy 重检。

    替代旧 answer_library_question(generate_answer=False)：旧版即使在「仅检索」模式
    也会徒劳地拉 10 条历史、构建 system prompt、format_rag_context（agent 路径全部
    丢弃不用），是真实的死重量；这里一刀切掉。
    """
    top_k_used = clamp_rag_top_k(top_k)
    rows, used_fallback, stats, report, focus_paper_id = await gather_library_rows(
        session, message, top_k=top_k_used, topic_id=topic_id, strategy=strategy
    )
    grade, score_stats = grade_retrieval(report, top_k_used=top_k_used)
    rag_sources = order_rag_rows(
        await enrich_rag_sources(session, rows), focus_paper_id
    )
    rag_meta: dict[str, Any] = {
        "hits": len(rag_sources),
        "vectorized_papers": stats.get("vectorized", 0),
        "total_papers": stats.get("total", 0),
        "used_fallback": used_fallback,
        "embed_ok": report.embed_ok,
        "search_ok": report.search_ok,
        "rerank_ok": report.rerank_ok,
        "top_k": top_k_used,
        "grade": grade,
        "score_stats": score_stats,
        "hint": rag_hint_message(
            stats,
            len(rag_sources),
            used_fallback=used_fallback,
            focus_paper_id=focus_paper_id,
        ),
        "tool": "ask_rag",
    }
    if focus_paper_id:
        rag_meta["focus_paper_id"] = focus_paper_id
    if report.error:
        rag_meta["error"] = report.error
    # GraphRAG 路径信息：让前端能展示"匹配到哪些实体、投票出哪些论文"
    graph_rag_info = getattr(report, "graph_rag", None)
    if graph_rag_info:
        rag_meta["graph_rag"] = graph_rag_info
    return rag_sources, rag_meta
