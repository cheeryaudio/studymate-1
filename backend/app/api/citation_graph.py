# 引文网络图谱 REST（P1-3）：拉某篇论文的 OpenAlex 引文/被引/相似工作，标注库内外，
# 库外节点可一键加入文献库（复用既有下载链路）。
from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.tasks import queue_download_task
from app.database import get_db
from app.models.paper import Paper, PaperSource, PaperStatus
from app.rag.paper_identity import find_existing_paper_any_status
from app.queue import enqueue_download
from app.rag.paper_identity import (
    active_library_papers,
    identity_keys,
    paper_identity_keys,
)
from app.schemas.citation_graph import (
    AddCitationBody,
    AddCitationOut,
    CitationGraphOut,
)
from app.utils.logger import get_logger
from app.utils.openalex import fetch_citation_graph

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
    rel_limit: int = Query(20, ge=0, le=50),
    session: AsyncSession = Depends(get_db),
):
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")

    try:
        graph = await fetch_citation_graph(
            doi=paper.doi,
            title=paper.title,
            ref_limit=ref_limit,
            cite_limit=cite_limit,
            rel_limit=rel_limit,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[citation_graph] OpenAlex 拉取失败 paper=%s: %s", paper_id, e)
        raise HTTPException(status_code=502, detail=f"OpenAlex 拉取失败：{e}") from e

    if graph is None:
        raise HTTPException(
            status_code=404,
            detail="未能在 OpenAlex 找到该文献（缺 DOI 且标题搜索无命中）",
        )

    key_map = await _library_key_map(session)
    # 种子就是本地这篇
    seed = _mark(graph["seed"], key_map)
    seed["in_library"] = True
    seed["paper_id"] = paper_id
    nodes = [_mark(n, key_map) for n in graph["nodes"]]
    return CitationGraphOut(
        seed_id=graph["seed_id"],
        seed=seed,
        nodes=nodes,
        edges=graph["edges"],
    )


@router.post("/add", response_model=AddCitationOut)
async def add_citation_to_library(
    body: AddCitationBody, session: AsyncSession = Depends(get_db)
):
    """把图谱里的库外节点加入文献库并发起下载（复用 download 链路）。"""
    title = (body.title or "").strip()
    if not title and not body.doi:
        raise HTTPException(status_code=400, detail="缺少标题与 DOI，无法入库")

    doi = (body.doi or "").strip() or None

    # 判重先于 INSERT：原来先插一行再靠 queue_download_task 抛 409 回滚，
    # 而它的判据不含 rejected —— 之前被判不相关的论文能从引文图谱里再入一遍，
    # 文献库就出现两条同名记录。
    dup = await find_existing_paper_any_status(
        session, {"title": title, "doi": doi}
    )
    if dup is not None:
        raise HTTPException(
            status_code=409,
            detail=f"该文献已在库中（状态 {dup.status.value}），未重复入库",
        )

    url = f"https://doi.org/{doi}" if doi else None
    paper = Paper(
        id=str(uuid.uuid4()),
        title=title or "(无标题)",
        authors=json.dumps(body.authors, ensure_ascii=False) if body.authors else None,
        doi=doi,
        url=url,
        source=PaperSource.openalex,
        status=PaperStatus.found,
    )
    session.add(paper)
    await session.flush()

    try:
        task_id = await queue_download_task(session, paper)  # 含库内去重检查（可能 409）
    except HTTPException:
        await session.rollback()
        raise
    await session.commit()
    await enqueue_download(task_id)
    return AddCitationOut(paper_id=paper.id, task_id=task_id, status="downloading")
