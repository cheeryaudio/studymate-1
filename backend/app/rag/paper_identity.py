from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.paper import Paper, PaperStatus

ACTIVE_LIBRARY_STATUSES = (
    PaperStatus.found,
    PaperStatus.downloading,
    PaperStatus.downloaded,
    PaperStatus.analyzing,
    PaperStatus.pending_review,
    PaperStatus.preprocessing,
    PaperStatus.pending_vectorize,
    PaperStatus.vectorized,
)


def expanded_search_limit(requested: int, *, cap: int = 50) -> int:
    requested = max(1, int(requested))
    return min(max(requested * 3, requested + 10), cap)


def normalize_doi(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text)
    return text.strip().rstrip(".")


def normalize_arxiv_id(value: Any) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^https?://arxiv\.org/(abs|pdf)/", "", text, flags=re.I)
    text = re.sub(r"^arxiv:\s*", "", text, flags=re.I)
    text = re.sub(r"\.pdf$", "", text, flags=re.I)
    # 去版本后缀 v1 / v2 / ...：dedup 时同一篇的不同 revision 视为同一篇
    text = re.sub(r"v\d+$", "", text, flags=re.I)
    return text.strip().lower()


def normalize_title(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) >= 12 else ""


def identity_keys(meta: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    doi = normalize_doi(meta.get("doi"))
    arxiv_id = normalize_arxiv_id(meta.get("arxiv_id"))
    title = normalize_title(meta.get("title"))
    if doi:
        keys.add(f"doi:{doi}")
    if arxiv_id:
        keys.add(f"arxiv:{arxiv_id}")
    if title:
        keys.add(f"title:{title}")
    return keys


def paper_identity_keys(paper: Paper) -> set[str]:
    return identity_keys(
        {
            "doi": paper.doi,
            "arxiv_id": paper.arxiv_id,
            "title": paper.title,
        }
    )


async def active_library_papers(
    session: AsyncSession,
    *,
    exclude_paper_id: str | None = None,
) -> list[Paper]:
    stmt = select(Paper).where(Paper.status.in_(ACTIVE_LIBRARY_STATUSES))
    if exclude_paper_id:
        stmt = stmt.where(Paper.id != exclude_paper_id)
    result = await session.execute(stmt)
    return list(result.scalars().all())


#: 含 rejected 的「库里已经有这条记录」判定用状态。
#:
#: ACTIVE_LIBRARY_STATUSES 刻意不含 rejected（相关性门控判定不相关的论文不该进检索），
#: 但它同时被当成「是否已入库」的判据，于是同一篇被 rejected 过的论文可以再插一行 ——
#: 文献库里就出现一模一样的两条（一条已拒绝、一条待确认）。判重要用这个更宽的集合，
#: 过滤检索结果才用 ACTIVE_LIBRARY_STATUSES。
DEDUP_LIBRARY_STATUSES = ACTIVE_LIBRARY_STATUSES + (PaperStatus.rejected,)


async def find_existing_paper_any_status(
    session: AsyncSession,
    meta: Mapping[str, Any],
    *,
    exclude_paper_id: str | None = None,
) -> Paper | None:
    """判重专用：把 rejected 也算「已存在」，避免同一篇重复入库。"""
    keys = identity_keys(meta)
    if not keys:
        return None
    stmt = select(Paper).where(Paper.status.in_(DEDUP_LIBRARY_STATUSES))
    if exclude_paper_id:
        stmt = stmt.where(Paper.id != exclude_paper_id)
    result = await session.execute(stmt)
    for paper in result.scalars().all():
        if keys & paper_identity_keys(paper):
            return paper
    return None


async def find_existing_paper(
    session: AsyncSession,
    meta: Mapping[str, Any],
    *,
    exclude_paper_id: str | None = None,
) -> Paper | None:
    keys = identity_keys(meta)
    if not keys:
        return None
    for paper in await active_library_papers(
        session, exclude_paper_id=exclude_paper_id
    ):
        if keys & paper_identity_keys(paper):
            return paper
    return None


async def filter_new_paper_metas(
    session: AsyncSession,
    papers: list[dict[str, Any]],
    *,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    existing_keys: set[str] = set()
    for paper in await active_library_papers(session):
        existing_keys.update(paper_identity_keys(paper))

    batch_keys: set[str] = set()
    fresh: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for meta in papers:
        keys = identity_keys(meta)
        if keys and (keys & existing_keys or keys & batch_keys):
            skipped.append(meta)
            continue
        fresh.append(meta)
        batch_keys.update(keys)
        if limit is not None and len(fresh) >= limit:
            break
    return fresh, skipped
