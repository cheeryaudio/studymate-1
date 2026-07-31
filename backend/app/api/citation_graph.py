# 引文网络图谱 REST：以本地文献为种子拉 OpenAlex 网络（参考/被引/相似 + 节点间相似度边），
# 标注库内外，库外节点可单个或批量加入文献库（复用既有下载链路）。
from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.tasks import queue_download_task
from app.database import get_db
from app.models.paper import Paper, PaperSource, PaperStatus
from app.queue import enqueue_download
from app.rag.paper_identity import (
    active_library_papers,
    find_existing_paper_any_status,
    identity_keys,
    paper_identity_keys,
)
from app.schemas.citation_graph import (
    AddCitationBody,
    AddCitationOut,
    BatchAddBody,
    BatchAddOut,
    BatchAddResult,
    CitationGraphOut,
)
from app.utils.logger import get_logger
from app.utils.openalex import build_citation_graph

router = APIRouter()
logger = get_logger(__name__)


async def _library_key_map(session: AsyncSession) -> dict[str, str]:
    """构建 身份键(doi:/arxiv:/title:) → paper_id 映射，用于批量标注节点是否在库内。"""
    out: dict[str, str] = {}
    for p in await active_library_papers(session):
        for k in paper_identity_keys(p):
            out.setdefault(k, p.id)
    return out


def _mark(node: dict, key_map: dict[str, str]) -> dict:
    keys = identity_keys({"doi": node.get("doi"), "title": node.get("title")})
    pid = next((key_map[k] for k in keys if k in key_map), None)
    node["in_library"] = pid is not None
    node["paper_id"] = pid
    return node


@router.get("/{paper_id}", response_model=CitationGraphOut)
async def get_citation_graph(
    paper_id: str,
    ref_limit: int = Query(25, ge=1, le=50),
    cite_limit: int = Query(25, ge=1, le=50),
    rel_limit: int = Query(10, ge=0, le=50),
    similarity_top_k: int = Query(4, ge=0, le=10),
    seed_openalex_id: str | None = Query(
        None, description="手动指定种子（标题匹配不准时）"
    ),
    expand: list[str] = Query(default=[], description="额外展开的 OpenAlex ID，可重复"),
    session: AsyncSession = Depends(get_db),
):
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")

    try:
        graph = await build_citation_graph(
            doi=paper.doi,
            title=paper.title,
            seed_openalex_id=seed_openalex_id,
            extra_seed_ids=expand,
            ref_limit=ref_limit,
            cite_limit=cite_limit,
            rel_limit=rel_limit,
            similarity_top_k=similarity_top_k,
        )
    except Exception as e:
        logger.warning("[citation_graph] OpenAlex 拉取失败 paper=%s: %s", paper_id, e)
        raise HTTPException(status_code=502, detail=f"OpenAlex 拉取失败：{e}") from e

    if graph is None:
        raise HTTPException(
            status_code=404,
            detail="未能在 OpenAlex 找到该文献（缺 DOI 且标题搜索无命中）",
        )

    key_map = await _library_key_map(session)
    # 主种子就是本地这篇
    seed = _mark(graph["seed"], key_map)
    seed["in_library"] = True
    seed["paper_id"] = paper_id
    nodes = [_mark(n, key_map) for n in graph["nodes"]]
    return CitationGraphOut(
        seed_id=graph["seed_id"],
        seed=seed,
        seed_ids=graph["seed_ids"],
        nodes=nodes,
        edges=graph["edges"],
        seed_confidence=graph["seed_confidence"],
        seed_resolved_by=graph["seed_resolved_by"],
        seed_candidates=graph["seed_candidates"],
    )


async def _add_one(session: AsyncSession, body: AddCitationBody) -> tuple[str, str]:
    """入库 + 排下载任务。返回 (paper_id, task_id)；失败抛 HTTPException。"""
    title = (body.title or "").strip()
    if not title and not body.doi:
        raise HTTPException(status_code=400, detail="缺少标题与 DOI，无法入库")

    doi = (body.doi or "").strip() or None

    # 判重先于 INSERT：原来先插一行再靠 queue_download_task 抛 409 回滚，
    # 而它的判据不含 rejected —— 之前被判不相关的论文能从引文图谱里再入一遍，
    # 文献库就出现两条同名记录。
    dup = await find_existing_paper_any_status(session, {"title": title, "doi": doi})
    if dup is not None:
        raise HTTPException(
            status_code=409,
            detail=f"该文献已在库中（状态 {dup.status.value}），未重复入库",
        )

    paper = Paper(
        id=str(uuid.uuid4()),
        title=title or "(无标题)",
        authors=json.dumps(body.authors, ensure_ascii=False) if body.authors else None,
        doi=doi,
        url=f"https://doi.org/{doi}" if doi else None,
        source=PaperSource.openalex,
        status=PaperStatus.found,
    )
    session.add(paper)
    await session.flush()

    try:
        task_id = await queue_download_task(
            session, paper
        )  # 含库内去重检查（可能 409）
    except HTTPException:
        await session.rollback()
        raise
    await session.commit()
    await enqueue_download(task_id)
    return paper.id, task_id


@router.post("/add", response_model=AddCitationOut)
async def add_citation_to_library(
    body: AddCitationBody, session: AsyncSession = Depends(get_db)
):
    """把图谱里的库外节点加入文献库并发起下载（复用 download 链路）。"""
    paper_id, task_id = await _add_one(session, body)
    return AddCitationOut(paper_id=paper_id, task_id=task_id, status="downloading")


@router.post("/add-batch", response_model=BatchAddOut)
async def add_citations_batch(
    body: BatchAddBody, session: AsyncSession = Depends(get_db)
):
    """框选/多选后一次性入库。单条失败不影响其余，逐条回报原因。"""
    if not body.items:
        raise HTTPException(status_code=400, detail="没有要加入的文献")
    if len(body.items) > 50:
        raise HTTPException(status_code=400, detail="一次最多加入 50 篇")

    results: list[BatchAddResult] = []
    for item in body.items:
        try:
            paper_id, task_id = await _add_one(session, item)
            results.append(
                BatchAddResult(
                    openalex_id=item.openalex_id,
                    title=item.title,
                    ok=True,
                    paper_id=paper_id,
                    task_id=task_id,
                )
            )
        except HTTPException as e:
            await session.rollback()
            results.append(
                BatchAddResult(
                    openalex_id=item.openalex_id,
                    title=item.title,
                    ok=False,
                    error=str(e.detail),
                )
            )
        except Exception as e:
            await session.rollback()
            logger.warning("[citation_graph] 批量入库失败 %s: %s", item.title[:60], e)
            results.append(
                BatchAddResult(
                    openalex_id=item.openalex_id,
                    title=item.title,
                    ok=False,
                    error=str(e),
                )
            )

    added = sum(1 for r in results if r.ok)
    return BatchAddOut(added=added, failed=len(results) - added, results=results)
