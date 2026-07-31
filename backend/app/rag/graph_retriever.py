# GraphRAG-style retrieval：从用户问题里抽实体 → 匹配 GraphEntity → 投票出最相关论文。
#
# 应用：在向量检索之前用图谱缩小候选范围。多个实体都指向同一篇 → 强信号；比纯
# 余弦相似度更鲁棒，能避免"语义近但主题不同"的噪声。
#
# 失败时降级到纯向量检索（库里没图谱、LLM 抽实体失败、零匹配，都会降级）。
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.graph import GraphEntity
from app.providers import get_llm_provider
from app.utils.logger import get_logger

logger = get_logger(__name__)


def _term_extract_timeout() -> float:
    """抽词 LLM 调用的硬超时（秒）。GraphRAG 抽词只是收窄候选的辅助步骤，不该
    堵在检索热路径上——某些 provider 非流式 / 推理型模型该调用要 20-30s，会把
    /api/chat/stream 拖过 Cloudflare 容忍度。超时即降级到分词 fallback。"""
    return float(getattr(get_settings(), "GRAPH_TERM_EXTRACT_TIMEOUT", 4.0) or 4.0)


@dataclass
class EntityHit:
    entity_id: str
    name: str
    importance: float
    paper_ids: list[str]


@dataclass
class PaperVote:
    paper_id: str
    score: float  # 加权得票（按实体 importance 累加）
    matched_entities: list[str]  # 命中此论文的实体名


@dataclass
class GraphCandidates:
    paper_ids: list[str]  # top-K 投票出的候选论文（按 score desc）
    votes: list[PaperVote]
    extracted_terms: list[str]  # 从用户消息抽出的查询词
    matched_entities: list[str]  # 真正匹配到 GraphEntity 的查询词子集


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _safe_json_list(raw: object) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    try:
        parsed = json.loads(str(raw))
        return [str(x) for x in parsed if x] if isinstance(parsed, list) else []
    except Exception:
        return []


async def extract_query_terms(query: str, *, max_terms: int = 8) -> list[str]:
    """LLM 抽实体；失败回退到简单分词（去停用词）。"""
    query = (query or "").strip()
    if not query:
        return []
    try:
        llm = get_llm_provider()
        prompt = f"""从用户的检索问题里抽出可能在学术文献中出现的具体实体/术语
（人名 / 算法 / 方法 / 概念 / 数据集 / 设备）。不要抽泛词如"研究/论文/分析/方法"。

用户问题：{query}

只输出 JSON 数组（最多 {max_terms} 个，按重要性降序）：
["term1", "term2", ...]"""
        resp = await asyncio.wait_for(
            llm.chat([{"role": "user", "content": prompt}]),
            timeout=_term_extract_timeout(),
        )
        clean = re.sub(r"```json|```", "", resp).strip()
        m = re.search(r"\[[\s\S]*\]", clean)
        if m:
            data = json.loads(m.group(0))
        else:
            data = json.loads(clean)
        out = [
            str(x).strip()
            for x in data
            if isinstance(x, (str, int, float)) and str(x).strip()
        ]
        return out[:max_terms]
    except Exception as e:
        logger.warning("[graph_rag] LLM 实体抽取失败，回退分词: %s", e)

    # 回退：按非字母数字切；过滤 1 字与极常见停用词
    STOP = {
        "the",
        "and",
        "for",
        "with",
        "you",
        "this",
        "that",
        "are",
        "what",
        "how",
        "why",
        "from",
        "about",
        "请",
        "问",
        "怎么",
        "什么",
        "如何",
        "为什么",
        "怎样",
        "可以",
        "需要",
        "我",
        "你",
        "他",
        "她",
        "它",
        "在",
        "和",
        "的",
        "了",
    }
    tokens = re.split(r"[\s,，。;；:：、!?！？()（）\[\]【】\"'" "''`～]+", query)
    out: list[str] = []
    seen: set[str] = set()
    for t in tokens:
        s = t.strip()
        if len(s) < 2:
            continue
        if _normalize(s) in STOP:
            continue
        if _normalize(s) in seen:
            continue
        seen.add(_normalize(s))
        out.append(s)
    return out[:max_terms]


async def match_entities(
    session: AsyncSession,
    terms: list[str],
) -> list[tuple[str, EntityHit]]:
    """为每个 term 找匹配的 GraphEntity。返回 [(term, hit), ...]，一个 term 可能命中多个实体。

    匹配策略：
      1. term lower-case 与 entity.name lower-case 互为子串
      2. term 与 entity.aliases 互为子串
    """
    terms_norm = [(t, _normalize(t)) for t in terms if t.strip()]
    if not terms_norm:
        return []
    rs = await session.execute(select(GraphEntity))
    all_ents = list(rs.scalars().all())
    out: list[tuple[str, EntityHit]] = []
    for ent in all_ents:
        name_n = _normalize(ent.name or "")
        aliases = [_normalize(a) for a in _safe_json_list(ent.aliases)]
        all_names = [name_n] + aliases
        for orig_term, term_n in terms_norm:
            if not term_n or len(term_n) < 2:
                continue
            matched = False
            for n in all_names:
                if not n:
                    continue
                if term_n == n:
                    matched = True
                    break
                # 子串匹配（双向）
                if len(term_n) >= 3 and term_n in n:
                    matched = True
                    break
                if len(n) >= 3 and n in term_n:
                    matched = True
                    break
            if matched:
                hit = EntityHit(
                    entity_id=ent.id,
                    name=ent.name or ent.id,
                    importance=float(ent.importance_score or 0.6),
                    paper_ids=_safe_json_list(ent.paper_ids),
                )
                out.append((orig_term, hit))
                break  # 同一 entity 不重复加给同一 term；继续下一个 entity
    return out


def vote_papers(
    matches: list[tuple[str, EntityHit]],
) -> list[PaperVote]:
    """对每个匹配实体，把它的 paper_ids 都加一票（按 importance 加权）。"""
    paper_scores: dict[str, float] = {}
    paper_entities: dict[str, list[str]] = {}
    for _term, hit in matches:
        weight = max(0.1, hit.importance)
        for pid in hit.paper_ids:
            paper_scores[pid] = paper_scores.get(pid, 0.0) + weight
            ents = paper_entities.setdefault(pid, [])
            if hit.name not in ents:
                ents.append(hit.name)
    out = [
        PaperVote(
            paper_id=pid, score=round(score, 3), matched_entities=paper_entities[pid]
        )
        for pid, score in paper_scores.items()
    ]
    out.sort(key=lambda v: -v.score)
    return out


async def find_candidate_papers(
    session: AsyncSession,
    query: str,
    *,
    top_k: int = 12,
) -> GraphCandidates:
    """端到端：query → 抽实体 → 匹配 → 投票 → top-K paper_ids。"""
    terms = await extract_query_terms(query)
    matches = await match_entities(session, terms)
    votes = vote_papers(matches)
    matched_terms = sorted({t for t, _ in matches})
    return GraphCandidates(
        paper_ids=[v.paper_id for v in votes[:top_k]],
        votes=votes[:top_k],
        extracted_terms=terms,
        matched_entities=matched_terms,
    )
