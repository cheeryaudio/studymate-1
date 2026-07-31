# 文献库统计、元数据回退检索（向量库无结果时）。
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.paper import Paper, PaperStatus


async def get_library_stats(session: AsyncSession) -> dict[str, int]:
    total = int(await session.scalar(select(func.count()).select_from(Paper)) or 0)
    vectorized = int(
        await session.scalar(
            select(func.count())
            .select_from(Paper)
            .where(Paper.status == PaperStatus.vectorized)
        )
        or 0
    )
    with_pdf = int(
        await session.scalar(
            select(func.count())
            .select_from(Paper)
            .where(Paper.local_path.isnot(None), Paper.local_path != "")
        )
        or 0
    )
    pending_pipeline = int(
        await session.scalar(
            select(func.count())
            .select_from(Paper)
            .where(
                Paper.status.in_(
                    [
                        PaperStatus.downloaded,
                        PaperStatus.preprocessing,
                        PaperStatus.pending_vectorize,
                        PaperStatus.pending_review,
                    ]
                )
            )
        )
        or 0
    )
    return {
        "total": total,
        "vectorized": vectorized,
        "with_pdf": with_pdf,
        "pending_pipeline": pending_pipeline,
    }


# 问「库里有没有 xx」时剥离套话，抽出检索主题
_LIBRARY_PREFIX_RE = re.compile(
    r"^(请问|请|帮我|能否|可以)?\s*"
    r"(我们|咱们)?的?\s*"
    r"(本地|文献库|论文库|库|库里|库中|库内|已入库|已下载)"
    r"(里|中|内|有没有|是否有|是否存在|有吗)?\s*",
    re.I,
)
_LIBRARY_SUFFIX_RE = re.compile(
    r"(相关)?的?(文章|论文|文献|资料|内容|研究)(吗|呢|？|\?)?\s*$",
    re.I,
)
_PRESENCE_MARKERS = ("有没有", "是否有", "是否存在", "有吗", "包含")

# 与阅读器/文献库跳转对话的 paper_id 写法一致
_PAPER_ID_RE = re.compile(
    r"paper_id\s*[:：]\s*"
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
    re.I,
)
_PAPER_ID_PAREN_RE = re.compile(
    r"[（(]\s*paper_id\s*[:：]\s*"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\s*[）)]",
    re.I,
)


def extract_focus_paper_id(message: str) -> str | None:
    """从用户消息解析指定文献 UUID（paper_id: …）。"""
    m = _PAPER_ID_RE.search(message or "")
    return m.group(1) if m else None


def extract_rag_search_query(message: str, *, focus_paper_id: str | None = None) -> str:
    """去掉 paper_id 等定位信息后，供向量/元数据检索的查询文本。"""
    text = (message or "").strip()
    text = _PAPER_ID_PAREN_RE.sub("", text)
    text = _PAPER_ID_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" ，,;；")
    if focus_paper_id:
        topic = extract_library_search_topic(text)
        return topic or text or message.strip()
    return extract_library_search_topic(text) or text or message.strip()


def order_rag_rows(
    rows: list[dict[str, Any]], focus_paper_id: str | None
) -> list[dict[str, Any]]:
    """将指定 paper_id 的片段排在来源列表最前（便于前端去重后仍置顶）。"""
    if not focus_paper_id or not rows:
        return list(rows)

    def sort_key(r: dict[str, Any]) -> tuple[int, float]:
        pid = str(r.get("paper_id", ""))
        score = float(r.get("score", 0.0))
        return (0 if pid == focus_paper_id else 1, -score)

    return sorted(rows, key=sort_key)


def _paper_metadata_row(paper: Paper) -> dict[str, Any]:
    snippet = (paper.analysis_summary or paper.abstract or "").strip()
    if not snippet:
        snippet = f"（文献《{paper.title or '无标题'}》，暂无摘要文本）"
    return {
        "text": f"标题：{paper.title or '（无标题）'}\n{snippet[:1500]}",
        "paper_id": paper.id,
        "title": paper.title or "",
        "score": 0.5,
        "source_type": "metadata",
    }


def is_library_presence_query(message: str) -> bool:
    """是否询问库内【是否存在】某主题（非「有哪些/总结/多少篇」）。"""
    text = message.strip()
    if any(
        k in text
        for k in ("哪些", "什么", "总结", "盘点", "列出", "多少篇", "几篇", "概况")
    ):
        return False
    if any(m in text for m in _PRESENCE_MARKERS):
        return True
    return bool(
        re.search(
            r"(库里|文献库|本地库).{0,12}(?:有没有|是否有|是否存在|有吗|包含)",
            text,
        )
    )


def extract_library_search_topic(message: str) -> str:
    """从「我们的库里有没有 transformer 相关文章」类问句抽出 transformer。"""
    text = message.strip()
    text = _LIBRARY_PREFIX_RE.sub("", text)
    text = re.sub(r"^(有没有|是否有|是否存在|有吗)\s*", "", text, flags=re.I)
    text = _LIBRARY_SUFFIX_RE.sub("", text)
    text = re.sub(r"[\s,，、；;]+", " ", text).strip()
    return text or message.strip()


def _query_terms(query: str) -> list[str]:
    topic = extract_library_search_topic(query)
    q = topic.strip()
    if not q:
        return []
    parts = re.split(r"[\s,，、；;]+", q)
    terms = [p.strip() for p in parts if len(p.strip()) >= 2]
    # 英文/数字主题允许更短，如 "ai"
    for p in re.findall(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,}", q):
        if p.lower() not in {t.lower() for t in terms}:
            terms.append(p)
    if len(q) >= 2 and q not in terms:
        terms.insert(0, q)
    return terms[:8]


async def load_paper_metadata_rows(
    session: AsyncSession,
    paper_ids: list[str],
) -> list[dict[str, Any]]:
    """按 ID 加载文献元数据行（限定单篇检索时向量无结果仍可提供上下文）。"""
    if not paper_ids:
        return []
    result = await session.execute(select(Paper).where(Paper.id.in_(paper_ids)))
    return [_paper_metadata_row(p) for p in result.scalars().all()]


async def search_papers_metadata(
    session: AsyncSession,
    query: str,
    *,
    limit: int = 6,
    paper_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """向量检索无结果时，用标题/摘要/分析摘要做关键词回退。"""
    if paper_ids:
        scoped = await load_paper_metadata_rows(session, paper_ids)
        if not scoped:
            return []
        terms = _query_terms(query)
        if not terms:
            return scoped[:limit]
        out: list[dict[str, Any]] = []
        for row in scoped:
            blob = f"{row.get('title', '')} {row.get('text', '')}".lower()
            if any(t.lower() in blob for t in terms):
                out.append(row)
        return out[:limit] if out else scoped[:limit]

    terms = _query_terms(query)
    if not terms:
        return []

    clauses = []
    for term in terms:
        pat = f"%{term}%"
        clauses.append(Paper.title.ilike(pat))
        clauses.append(Paper.abstract.ilike(pat))
        clauses.append(Paper.analysis_summary.ilike(pat))

    stmt = (
        select(Paper)
        .where(or_(*clauses))
        .order_by(Paper.updated_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return [_paper_metadata_row(p) for p in result.scalars().all()]


async def load_vectorized_library_digest(
    session: AsyncSession,
    *,
    max_papers: int = 40,
) -> str:
    """已 vectorized 文献的标题 + 分析摘要，供库级总结类问题使用。"""
    result = await session.execute(
        select(Paper)
        .where(Paper.status == PaperStatus.vectorized)
        .order_by(Paper.updated_at.desc())
        .limit(max_papers)
    )
    papers = list(result.scalars().all())
    if not papers:
        return ""
    lines: list[str] = []
    for i, p in enumerate(papers, start=1):
        summary = (p.analysis_summary or p.abstract or "").strip() or "（无摘要）"
        lines.append(
            f"{i}. paper_id={p.id}\n标题：{p.title or '（无标题）'}\n内容：{summary[:1200]}"
        )
    return "\n\n".join(lines)


async def enrich_rag_sources(session: AsyncSession, rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    ids = {str(r.get("paper_id", "")) for r in rows if r.get("paper_id")}
    if not ids:
        return list(rows)
    result = await session.execute(select(Paper).where(Paper.id.in_(list(ids))))
    papers = list(result.scalars().all())
    title_map = {p.id: (p.title or "").strip() for p in papers}
    filename_map = {
        p.id: (p.local_path or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
        for p in papers
    }
    enriched: list[dict] = []
    for r in rows:
        pid = str(r.get("paper_id", ""))
        enriched.append(
            {
                **r,
                "title": title_map.get(pid, ""),
                "filename": filename_map.get(pid, ""),
            }
        )
    return enriched


def rag_hint_message(
    stats: dict[str, int],
    hits: int,
    *,
    used_fallback: bool,
    focus_paper_id: str | None = None,
) -> str:
    v = stats.get("vectorized", 0)
    total = stats.get("total", 0)
    pending = stats.get("pending_pipeline", 0)
    if hits > 0:
        src = "文献元数据" if used_fallback else "向量库"
        scope = f"（仅 paper_id={focus_paper_id}）" if focus_paper_id else ""
        return f"已从{src}检索到 {hits} 条相关内容{scope}（已向量化 {v}/{total} 篇）。"
    if v == 0:
        if pending > 0:
            return (
                f"文献库共有 {total} 篇，但尚无已完成向量化的文献（{pending} 篇待预处理/向量化）。"
                "请在「文献库」确认入库或等待向量化完成后，对话才能基于全文片段检索。"
                "Embedding 与 Rerank 用于：查询向量化、Qdrant 召回与结果重排。"
            )
        return (
            f"文献库暂无已向量化文献（共 {total} 篇）。"
            "请先导入/下载 PDF 并完成预处理与向量化；配置的 Embedding 用于写入向量库，Rerank 用于检索结果排序。"
        )
    return (
        f"向量库未匹配到与问题相关的片段（已向量化 {v} 篇）。"
        "可换关键词、在文献库确认相关文献已 vectorized，或检查 Embedding/Qdrant 配置。"
    )
