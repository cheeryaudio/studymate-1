# LLM-driven topic classification for papers.
#
# Given a paper (title + abstract) and the user's current topic list, ask the LLM:
#   - Pick the best matching existing topic (slug), or
#   - Propose a new topic name (if allow_new=True and no existing topic fits)
#
# The caller assigns the result via paper_topics (with source='auto' or 'user').
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.paper import Paper
from app.models.topic import PaperTopic, Topic
from app.providers import get_llm_provider
from app.utils.logger import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class ClassificationResult:
    topic_id: str | None         # 命中的现有 topic
    proposed_new: str | None     # 新建主题的建议名（allow_new=True 且 LLM 觉得需要时）
    relevance: float             # 0-1 LLM 置信度
    reason: str                  # 一句话理由


def _parse_json(text: str) -> dict:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.IGNORECASE)
        t = re.sub(r"\s*```$", "", t)
    return json.loads(t)


async def classify_paper(
    session: AsyncSession,
    paper_id: str,
    *,
    allow_new: bool = True,
) -> Optional[ClassificationResult]:
    """让 LLM 给一篇论文挑主题。返回 None 表示无法分类（LLM 失败 / 论文缺失）。"""
    paper = await session.get(Paper, paper_id)
    if paper is None:
        return None
    title = (paper.title or "").strip()
    abstract = (paper.abstract or "")[:1500]

    rs = await session.execute(select(Topic).order_by(Topic.name.asc()))
    topics = list(rs.scalars().all())

    topics_block = "（库内还没有任何 topic）"
    if topics:
        topics_block = "\n".join(
            f"- {t.slug} | {t.name} | {(t.description or '')[:80]}"
            for t in topics
        )

    new_clause = (
        "如果没有任何主题合适，可建议一个新主题名（10 字以内）："
        '"propose_new": "新主题名"；否则置为 null'
        if allow_new
        else "**只能**从已有主题列表中选；没有合适的就让 topic_slug=null"
    )

    prompt = f"""你是学术研究助手，需要给一篇论文挑选最匹配的研究主题。

论文标题：{title}
摘要：{abstract}

已有主题列表（slug | 名称 | 简介）：
{topics_block}

任务：
1. 在已有主题里选最匹配的一个，输出它的 slug（"topic_slug"）
2. 给出 relevance（0-1 浮点，置信度）
3. 一句中文理由（"reason"，<20 字）
4. {new_clause}

只输出 JSON，不要其他文字：
{{
  "topic_slug": "slug 字符串 或 null",
  "propose_new": "新主题名 或 null",
  "relevance": 0.0到1.0,
  "reason": "一句话理由"
}}
"""

    try:
        llm = get_llm_provider()
        resp = await llm.chat([{"role": "user", "content": prompt}])
        data = _parse_json(resp)
    except Exception as e:
        logger.warning("[topic_classifier] LLM 失败 paper_id=%s: %s", paper_id, e)
        return None

    slug = (data.get("topic_slug") or "").strip() or None
    propose_new = (data.get("propose_new") or "").strip() or None
    try:
        rel = float(data.get("relevance", 0.5))
    except (TypeError, ValueError):
        rel = 0.5
    rel = max(0.0, min(1.0, rel))
    reason = str(data.get("reason") or "")[:80]

    topic_id: str | None = None
    if slug:
        match = next((t for t in topics if t.slug == slug), None)
        if match is not None:
            topic_id = match.id

    return ClassificationResult(
        topic_id=topic_id,
        proposed_new=propose_new if allow_new else None,
        relevance=rel,
        reason=reason,
    )


async def apply_classification(
    session: AsyncSession,
    paper_id: str,
    result: ClassificationResult,
    *,
    auto_create_new: bool = True,
    source: str = "auto",
) -> dict:
    """根据 classify_paper 结果落库。返回 {'topic_id', 'topic_name', 'created_new', 'source'}。"""
    from app.api.topics import _slugify

    paper = await session.get(Paper, paper_id)
    if paper is None:
        return {"error": "paper_not_found"}

    target_topic_id: str | None = result.topic_id
    created_new = False

    if target_topic_id is None and auto_create_new and result.proposed_new:
        name = result.proposed_new.strip()
        slug = _slugify(name)
        # 同 slug 已存在则复用
        rs = await session.execute(
            select(Topic).where((Topic.slug == slug) | (Topic.name == name))
        )
        existing = rs.scalar_one_or_none()
        if existing is not None:
            target_topic_id = existing.id
        else:
            import uuid as _uuid

            t = Topic(
                id=str(_uuid.uuid4()),
                name=name[:80],
                slug=slug,
                description=f"由 agent 自动创建（{result.reason}）",
                color="6b7280",  # neutral gray
                is_auto=True,
            )
            session.add(t)
            await session.flush()
            target_topic_id = t.id
            created_new = True

    if target_topic_id is None:
        return {"topic_id": None, "topic_name": None, "created_new": False, "reason": result.reason}

    # 检查是否已分类
    rs = await session.execute(
        select(PaperTopic).where(
            (PaperTopic.paper_id == paper_id) & (PaperTopic.topic_id == target_topic_id)
        )
    )
    existing_pt = rs.scalar_one_or_none()
    if existing_pt is None:
        session.add(
            PaperTopic(
                paper_id=paper_id,
                topic_id=target_topic_id,
                relevance=result.relevance,
                source=source,
            )
        )
    else:
        existing_pt.relevance = max(existing_pt.relevance, result.relevance)
    await session.commit()

    name_rs = await session.execute(select(Topic).where(Topic.id == target_topic_id))
    topic = name_rs.scalar_one()
    return {
        "topic_id": target_topic_id,
        "topic_name": topic.name,
        "topic_slug": topic.slug,
        "created_new": created_new,
        "relevance": result.relevance,
        "reason": result.reason,
        "source": source,
    }
