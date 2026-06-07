# 文献库 RAG 问答：检索、元数据回退、提示组装与流式回答（chat / agent 共用）。
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.identity_loader import agent_identity_prompt
from app.config import get_settings, llm_is_ready
from app.rag.rag_settings import clamp_rag_top_k
from app.models.conversation import Message
from app.providers import get_llm_provider
from app.rag.library_helpers import (
    enrich_rag_sources,
    extract_focus_paper_id,
    extract_library_search_topic,
    extract_rag_search_query,
    get_library_stats,
    is_library_presence_query,
    load_paper_metadata_rows,
    load_vectorized_library_digest,
    order_rag_rows,
    rag_hint_message,
    search_papers_metadata,
)
from app.rag.retriever import Retriever


def format_rag_context(rows: list[dict]) -> str:
    parts: list[str] = []
    for i, r in enumerate(rows):
        text = str(r.get("text", ""))
        pid = str(r.get("paper_id", ""))
        title = str(r.get("title", "")).strip()
        src = str(r.get("source_type", "vector"))
        head = f"[{i + 1}]"
        if title:
            head += f" 《{title}》"
        parts.append(f"{head} {text}\n来源：paper_id={pid}（{src}）")
    return "\n\n".join(parts)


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
    vector_query = search_topic if search_topic != search_query.strip() else search_query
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
            return [], False, stats, type("R", (), {"chunks": [], "embed_ok": True, "search_ok": True, "rerank_ok": False, "error": None})(), focus_paper_id
        if filter_ids:
            filter_ids = [pid for pid in filter_ids if pid in topic_paper_ids]
            if not filter_ids:
                return [], False, stats, type("R", (), {"chunks": [], "embed_ok": True, "search_ok": True, "rerank_ok": False, "error": None})(), focus_paper_id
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
                    {"paper_id": v.paper_id, "score": v.score, "entities": v.matched_entities}
                    for v in candidates.votes
                ],
            }
            if candidates.paper_ids:
                # 与 topic_id / focus 过滤求交
                if filter_ids:
                    intersect = [p for p in candidates.paper_ids if p in set(filter_ids)]
                    filter_ids = intersect if intersect else filter_ids
                else:
                    filter_ids = candidates.paper_ids
            elif strategy == "graph":
                # 严格图谱模式：0 命中即返空
                return [], False, stats, type("R", (), {"chunks": [], "embed_ok": True, "search_ok": True, "rerank_ok": False, "error": None})(), focus_paper_id
            # hybrid 模式 + 0 命中：保持 filter_ids 不变，继续走纯向量
        except Exception as e:
            logger.warning("[library_rag] graph strategy failed, fallback to vector: %s", e)
            graph_info["error"] = str(e)

    report = await Retriever().retrieve_report(
        vector_query,
        top_k=top_k,
        filter_paper_ids=filter_ids,
    )
    # 把 graph_info 挂到 report 上（report 是 dataclass-like，可加属性）
    try:
        setattr(report, "graph_rag", graph_info)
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
        meta_rows2 = await search_papers_metadata(session, message, limit=top_k)
        if meta_rows2:
            rows = meta_rows2
            used_fallback = True

    rows = order_rag_rows(rows, focus_paper_id)
    return rows, used_fallback, stats, report, focus_paper_id


async def vector_context_block(query: str, *, top_k: int = 8) -> str:
    """供已弃用的 /api/research SSE 使用的向量上下文块。"""
    formatted, _ = await Retriever().retrieve_with_context(query, top_k=top_k)
    if formatted.strip():
        return formatted
    return "（暂未从向量库检索到相关片段。）"


async def answer_library_question(
    session: AsyncSession,
    conversation_id: str,
    message: str,
    mode: str,
    *,
    tool_name: str = "ask_rag",
    top_k: int | None = None,
    topic_id: str | None = None,
    strategy: str = "hybrid",
    generate_answer: bool = True,
) -> tuple[list[str], list[dict], dict[str, Any]]:
    """基于本地文献库检索并流式生成回答。

    generate_answer=False：只检索、不调 LLM 生成 prose（返回 chunks=[]）。用于
    agent loop 内的 query_library_rag——agent 会拿 sources 自己合成最终答案，工具
    再生成一遍 prose 是纯浪费（observation 里 answer 字段本就被 _trim 丢弃），且把
    一次慢 LLM 调用堵在工具执行里，拖长「running query library rag」。

    topic_id：可选，限定检索范围只在某个主题下的论文中。
    strategy：vector | graph | hybrid（默认）。详见 gather_library_rows。
    """
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(10)
    )
    hist_result = await session.execute(stmt)
    history = list(reversed(list(hist_result.scalars().all())))

    top_k_used = clamp_rag_top_k(top_k)
    rows, used_fallback, stats, report, focus_paper_id = await gather_library_rows(
        session, message, top_k=top_k_used, topic_id=topic_id, strategy=strategy
    )
    presence_q = is_library_presence_query(message)
    search_topic = extract_rag_search_query(message, focus_paper_id=focus_paper_id)

    openai_msgs: list[dict[str, str]] = [
        {"role": "system", "content": agent_identity_prompt(mode=mode)},
    ]

    if tool_name == "summarize_library":
        digest = await load_vectorized_library_digest(session)
        if digest:
            openai_msgs.append(
                {
                    "role": "system",
                    "content": (
                        "以下是文献库中已完成向量化的全部文献摘要，请据此总结：\n\n"
                        f"{digest}"
                    ),
                }
            )
        elif rows:
            ctx = format_rag_context(rows)
            openai_msgs.append(
                {
                    "role": "system",
                    "content": "以下是与问题相关的文献库内容：\n\n" + ctx,
                }
            )
    elif rows:
        ctx = format_rag_context(rows)
        if focus_paper_id:
            lead = (
                f"【系统已限定单篇文献】paper_id={focus_paper_id}；检索主题：「{search_topic}」。"
                f"共 {len(rows)} 条片段（Top-K={top_k_used}）。请仅依据该文献内容回答，勿引用库内其他论文。"
            )
        else:
            lead = (
                f"【系统已查询本地文献库】检索主题：「{search_topic}」。"
                f"共 {len(rows)} 条匹配记录（本次 Top-K={top_k_used}）。"
            )
        if presence_q:
            lead += "用户询问库内是否存在相关文献：请明确回答「有」或「没有」，并列出匹配文献标题。"
        relevance = (
            "请仅根据以上内容回答，勿声称无法访问文献库或外网数据库。"
            "若用户要求特定篇数：按相关度介绍文献；末尾相似度较低的片段可能不相关，"
            "应甄别后如实说明实际相关篇数与内容，勿强行凑满条数。"
        )
        openai_msgs.append(
            {
                "role": "system",
                "content": f"{lead}\n\n{ctx}\n\n{relevance}",
            }
        )
    else:
        hint = rag_hint_message(stats, 0, used_fallback=used_fallback)
        if report.error:
            hint += f" 技术原因：{report.error}"
        stats_line = (
            f"【文献库统计】共 {stats.get('total', 0)} 篇，"
            f"已向量化 {stats.get('vectorized', 0)} 篇，"
            f"有 PDF {stats.get('with_pdf', 0)} 篇。"
        )
        if presence_q:
            answer_guide = (
                f"【系统已查询本地文献库】未在标题/摘要/向量片段中找到与「{search_topic}」明显匹配的文献。"
                f"{stats_line}\n"
                "请直接告诉用户：当前本地库内未检索到该主题相关文献（勿扯 PubMed/Google Scholar）。"
                "若向量化篇数为 0，说明需先在文献库完成导入与向量化。"
            )
        else:
            answer_guide = (
                f"【系统已查询本地文献库】未检索到与问题直接相关的片段。{stats_line}\n"
                f"{hint} 请据此如实说明，不要编造论文，不要使用外网数据库无法访问的套话。"
            )
        openai_msgs.append({"role": "system", "content": answer_guide})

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
        "hint": rag_hint_message(
            stats,
            len(rag_sources),
            used_fallback=used_fallback,
            focus_paper_id=focus_paper_id,
        ),
        "tool": tool_name,
    }
    if focus_paper_id:
        rag_meta["focus_paper_id"] = focus_paper_id
    if report.error:
        rag_meta["error"] = report.error
    # GraphRAG 路径信息：让前端能展示"匹配到哪些实体、投票出哪些论文"
    graph_rag_info = getattr(report, "graph_rag", None)
    if graph_rag_info:
        rag_meta["graph_rag"] = graph_rag_info

    for m in history:
        if m.role in ("user", "assistant", "system"):
            openai_msgs.append({"role": m.role, "content": m.content})

    chunks: list[str] = []
    # 仅检索模式：跳过 prose 生成，把上下文交给调用方（agent）自行合成。
    if not generate_answer:
        return chunks, rag_sources, rag_meta

    if not llm_is_ready(get_settings()):
        chunks.append(
            "当前 LLM 未就绪：云厂商需配置 API Key；Ollama 需配置 Base URL（Key 可留空）。"
            "若在 Docker 内访问宿主机 Ollama，请使用 http://host.docker.internal:11434/v1 而非 localhost。"
        )
        return chunks, rag_sources, rag_meta

    llm = get_llm_provider()
    async for token in llm.chat_stream(openai_msgs):
        chunks.append(token)
    return chunks, rag_sources, rag_meta
