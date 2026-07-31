"""候选论文获取服务：外搜请求解析 → 相关性门控 → 候选批次 → 下载排队。

这段逻辑此前整个住在 `app/api/chat.py` 的私有函数里，而 `agent_executor` 和
`orchestrator` 都要用，于是它们反向 `from app.api.chat import _private_fn`——
agent 层依赖 HTTP 层。搬到 service 层后依赖方向恢复正常，且这些函数第一次
变得可以脱离 FastAPI 请求上下文单独测试。

注意：这里只搬运，不改行为。相关性门控（过半论文被判 rejected）是刻意设计，
见 reference_paper_status_gate；要调整阈值请改 filter_papers_by_relevance。
"""

from __future__ import annotations

import json
import re
import uuid

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat_candidate import (
    CandidateBatchStatus,
    CandidateItemStatus,
    ChatPaperBatch,
    ChatPaperCandidate,
)
from app.models.paper import Paper, PaperStatus, paper_source_from_raw
from app.providers import get_llm_provider
from app.queue import enqueue_download
from app.rag.paper_identity import filter_new_paper_metas
from app.schemas.chat import ChatPaperBatchOut, ChatPaperCandidateOut
from app.services.downloads import queue_download_task
from app.utils.logger import get_logger

logger = get_logger(__name__)


def parse_authors(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x) for x in data if x]
    except Exception:
        pass
    return [x.strip() for x in re.split(r"[,;，、]", raw) if x.strip()]


def paper_from_search_meta(meta: dict) -> Paper:
    authors = meta.get("authors") or []
    if not isinstance(authors, list):
        authors = []
    return Paper(
        id=str(uuid.uuid4()),
        title=str(meta.get("title") or ""),
        authors=json.dumps(authors, ensure_ascii=False),
        abstract=str(meta.get("abstract") or ""),
        doi=meta.get("doi"),
        arxiv_id=meta.get("arxiv_id"),
        url=meta.get("url"),
        source=paper_source_from_raw(meta.get("source")),
        status=PaperStatus.found,
    )


def looks_like_paper_download_request(message: str) -> bool:
    text = message.lower()
    has_paper = any(
        k in text for k in ("论文", "文章", "paper", "papers", "article", "articles")
    )
    has_action = any(
        k in text for k in ("下载", "找", "搜索", "检索", "download", "find", "search")
    )
    return has_paper and has_action


def looks_like_confirm_request(message: str) -> bool:
    text = message.strip().lower()
    return any(
        k in text
        for k in (
            "确认",
            "下载这些",
            "下载剩余",
            "开始下载",
            "confirm",
            "download them",
        )
    )


async def latest_pending_batch(
    session: AsyncSession,
    conversation_id: str,
) -> ChatPaperBatch | None:
    result = await session.execute(
        select(ChatPaperBatch)
        .where(
            ChatPaperBatch.conversation_id == conversation_id,
            ChatPaperBatch.status == CandidateBatchStatus.pending,
        )
        .order_by(ChatPaperBatch.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def parse_search_request(
    message: str,
    sources: list[str],
    *,
    research_focus: str = "",
) -> tuple[str, int]:
    """提取 arxiv/PubMed 等数据库要用的英文关键词与数量。

    若提供 research_focus（来自用户长期记忆的 goal/fact），会把它注入提示词，
    让 LLM 把用户的具体研究方向编入关键词，避免出现"survey"这种宽泛词。
    """
    labels = {
        "arxiv": "arXiv",
        "semantic_scholar": "Semantic Scholar",
        "pubmed": "PubMed",
    }
    src_str = "、".join(labels.get(s, s) for s in sources)
    parsed_query = message.strip()
    parsed_max = 5
    m = re.search(r"(\d+)\s*(?:篇|个|papers?|articles?)", message, re.IGNORECASE)
    if m:
        parsed_max = int(m.group(1))
    try:
        llm = get_llm_provider()
        focus_block = ""
        if research_focus.strip():
            focus_block = (
                "\n\n用户长期研究方向（必须把对应领域词编入关键词，否则会拉到无关论文）：\n"
                f"{research_focus.strip()}\n"
            )
        parse_prompt = f"""从用户的论文下载请求中提取搜索参数。
用户输入：{message}
本次将检索以下数据库：{src_str}。请给出适合上述各库检索的通用英文关键词（3–6 个词；若含 PubMed 可兼顾生物医学常用表达）。{focus_block}
只输出JSON，不要其他文字：
{{"query": "英文关键词短语", "max_results": 用户指定数量默认5最大20}}
示例：输入"帮我下载3篇代谢组学论文" 输出{{"query":"metabolomics analysis methods","max_results":3}}"""
        parse_resp = await llm.chat([{"role": "user", "content": parse_prompt}])
        clean = re.sub(r"```json|```", "", parse_resp).strip()
        parsed = json.loads(clean)
        parsed_query = str(parsed.get("query") or parsed_query).strip() or parsed_query
        parsed_max = int(parsed.get("max_results", parsed_max))
    except Exception as e:
        logger.warning("论文下载意图解析失败，使用原始查询: %s", e)
    return parsed_query, max(1, min(20, parsed_max))


async def filter_papers_by_relevance(
    user_request: str,
    papers: list[dict],
    threshold: float,
    *,
    research_focus: str = "",
) -> tuple[list[dict], list[dict]]:
    """让 LLM 对照用户当前请求 + 长期研究方向评估每篇候选的相关性，剔除明显跑题的结果。

    返回 (保留, 剔除)。LLM 失败时返回原列表不做过滤，保持降级可用。
    剔除项形如 {"title", "score", "reason", "source"}，便于上层写入 agent 事件。
    """
    if not papers:
        return [], []
    try:
        llm = get_llm_provider()
    except Exception as e:
        logger.warning("无法获取 LLM，跳过相关性过滤: %s", e)
        return papers, []

    items_json = json.dumps(
        [
            {
                "i": idx,
                "title": (p.get("title") or "")[:300],
                "abstract": (p.get("abstract") or "")[:600],
            }
            for idx, p in enumerate(papers)
        ],
        ensure_ascii=False,
    )

    focus_block = ""
    if research_focus.strip():
        focus_block = (
            "\n用户长期研究方向（来自记忆，权重高于本次请求文字本身）：\n"
            f"{research_focus.strip()}\n"
        )

    prompt = f"""判断每篇候选论文与用户检索意图的相关性。

用户本次请求（可能为中文，请理解其真实意图）：
{user_request}
{focus_block}
候选论文（JSON 数组，i 是索引）：
{items_json}

评分标准（按【请求 ∩ 长期方向】严格判定，宁缺勿滥）：
- 1.0：明确直接相关（主题、方法或问题与用户请求和研究方向都高度吻合）
- 0.7：相关方向但子领域不同
- 0.4：边缘相关（仅共享关键词；对用户研究方向几乎无价值）
- 0.0：完全不相关（即使共享某个泛词如 survey/analysis 也算不相关）

只输出 JSON，不要其他文字。结构：
{{"scores":[{{"i":索引,"score":0.0到1.0的浮点数,"reason":"10字以内中文理由"}}]}}"""

    try:
        resp = await llm.chat([{"role": "user", "content": prompt}])
        clean = re.sub(r"```json|```", "", resp).strip()
        parsed = json.loads(clean)
        raw_scores = parsed.get("scores") or []
        score_map: dict[int, tuple[float, str]] = {}
        for s in raw_scores:
            if isinstance(s, dict) and "i" in s:
                try:
                    idx = int(s["i"])
                    score = float(s.get("score", 0.0))
                except (TypeError, ValueError):
                    continue
                score_map[idx] = (score, str(s.get("reason") or ""))
    except Exception as e:
        logger.warning("相关性过滤 LLM 解析失败，跳过过滤: %s", e)
        return papers, []

    kept: list[dict] = []
    rejected: list[dict] = []
    for idx, p in enumerate(papers):
        score, reason = score_map.get(idx, (1.0, ""))
        if score >= threshold:
            kept.append(p)
        else:
            rejected.append(
                {
                    "title": p.get("title") or "",
                    "score": round(score, 2),
                    "reason": reason,
                    "source": p.get("source") or "",
                    "url": p.get("url") or "",
                }
            )
    return kept, rejected


async def create_candidate_batch(
    session: AsyncSession,
    conversation_id: str,
    assistant_message_id: str,
    query: str,
    papers: list[dict],
    *,
    limit: int | None = None,
) -> ChatPaperBatch:
    fresh_papers, skipped_existing = await filter_new_paper_metas(
        session,
        papers,
        limit=limit,
    )
    # 同一条 assistant message 可能因为 agent 并行 / 多轮 search_external_papers 触发多次。
    # 如果已有 pending batch，复用（更新 query + 追加新候选），避免插出多条 batch 导致 MultipleResultsFound。
    existing_q = await session.execute(
        select(ChatPaperBatch)
        .where(ChatPaperBatch.assistant_message_id == assistant_message_id)
        .order_by(ChatPaperBatch.created_at.desc())
        .limit(1)
    )
    batch = existing_q.scalars().first()
    if batch is None:
        batch = ChatPaperBatch(
            id=str(uuid.uuid4()),
            conversation_id=conversation_id,
            assistant_message_id=assistant_message_id,
            query=query,
            status=(
                CandidateBatchStatus.pending
                if fresh_papers
                else CandidateBatchStatus.empty
            ),
        )
        session.add(batch)
    else:
        # 合并 query（拼接），状态按新候选决定
        if query and query not in (batch.query or ""):
            batch.query = (batch.query + " | " + query) if batch.query else query
        if fresh_papers and batch.status == CandidateBatchStatus.empty:
            batch.status = CandidateBatchStatus.pending
    if skipped_existing:
        logger.info(
            "跳过 %s 篇已在库内的外搜候选 query=%s",
            len(skipped_existing),
            query,
        )
    # 先把所有 paper INSERT flush 落库，再加 candidate。否则 SQLAlchemy 的
    # unit-of-work 可能把 candidate INSERT 排在 paper 之前 —— 开启 foreign_keys=ON
    # 之后会立即触发 FOREIGN KEY constraint failed。
    new_papers: list[Paper] = []
    for meta in fresh_papers:
        paper = paper_from_search_meta(meta)
        session.add(paper)
        new_papers.append(paper)
    if new_papers:
        await session.flush()
    for paper in new_papers:
        session.add(
            ChatPaperCandidate(
                id=str(uuid.uuid4()),
                batch_id=batch.id,
                paper_id=paper.id,
                status=CandidateItemStatus.pending,
            )
        )
    await session.commit()
    return batch


async def queue_candidate_downloads(
    session: AsyncSession,
    batch: ChatPaperBatch,
    background_tasks: BackgroundTasks,
) -> int:
    rows = (
        await session.execute(
            select(ChatPaperCandidate, Paper)
            .join(Paper, Paper.id == ChatPaperCandidate.paper_id)
            .where(
                ChatPaperCandidate.batch_id == batch.id,
                ChatPaperCandidate.status == CandidateItemStatus.pending,
            )
        )
    ).all()
    queued = 0
    for candidate, paper in rows:
        try:
            task_id = await queue_download_task(session, paper)
        except HTTPException as e:
            if e.status_code != 409:
                raise
            candidate.status = CandidateItemStatus.cancelled
            if paper.status == PaperStatus.found:
                paper.status = PaperStatus.rejected
            logger.info("跳过已在库内的下载候选 paper_id=%s", paper.id)
            continue
        candidate.status = CandidateItemStatus.queued
        candidate.task_id = task_id
        await enqueue_download(task_id)
        queued += 1
    batch.status = CandidateBatchStatus.queued if queued else CandidateBatchStatus.empty

    # 用户确认下载 = 这轮对话产生了真实产物 → 升格为研究任务，并把论文挂进去。
    # 以前这些论文只是散进全库，下次回来完全看不出它们属于哪一次研究。
    if queued:
        try:
            from app.services.research_task import attach_papers_to_conversation_task

            await attach_papers_to_conversation_task(
                session,
                batch.conversation_id,
                [paper.id for _c, paper in rows],
                commit=False,
            )
        except Exception as e:  # 挂载失败绝不能影响下载本身
            logger.warning("[research_task] 论文挂载失败（已吞）：%s", e)

    await session.commit()
    return queued


# ---- 候选批次的对外表示（agent SSE 与 REST 共用同一份序列化）----


def candidate_out(candidate: ChatPaperCandidate, paper: Paper) -> ChatPaperCandidateOut:
    return ChatPaperCandidateOut(
        id=candidate.id,
        paper_id=paper.id,
        status=(
            candidate.status.value
            if hasattr(candidate.status, "value")
            else str(candidate.status)
        ),
        task_id=candidate.task_id,
        title=paper.title or "",
        authors=parse_authors(paper.authors),
        abstract=paper.abstract,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        url=paper.url,
        source=paper.source.value if paper.source else None,
        relevance_score=paper.relevance_score,
    )


async def batch_out(session: AsyncSession, batch: ChatPaperBatch) -> ChatPaperBatchOut:
    stmt = (
        select(ChatPaperCandidate, Paper)
        .join(Paper, Paper.id == ChatPaperCandidate.paper_id)
        .where(ChatPaperCandidate.batch_id == batch.id)
        .order_by(ChatPaperCandidate.created_at.asc())
    )
    rows = (await session.execute(stmt)).all()
    return ChatPaperBatchOut(
        id=batch.id,
        conversation_id=batch.conversation_id,
        assistant_message_id=batch.assistant_message_id,
        query=batch.query,
        status=(
            batch.status.value if hasattr(batch.status, "value") else str(batch.status)
        ),
        candidates=[candidate_out(candidate, paper) for candidate, paper in rows],
    )
