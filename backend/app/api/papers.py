# 文献 REST：分页列表、详情、待定区、状态流转与软删除。

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.preprocess_agent import PreprocessAgent
from app.agents.vectorize_agent import VectorizeAgent
from app.auth import get_current_user
from app.database import AsyncSessionLocal, get_db
from app.models.paper import Paper, PaperStatus
from app.models.paper_translation import PaperTranslation, PaperTranslationStatus
from app.models.task import AgentTask
from app.models.user import User
from app.queue import enqueue_preprocess_vectorize
from app.schemas.papers import (
    DeletePaperResponse,
    ImportPapersResponse,
    PaperListResponse,
    PaperOut,
    PaperStatusPatchBody,
    PaperTextOut,
    PaperTranslationOut,
)
from app.schemas.tasks import TaskListResponse, TaskOut
from app.utils.file_manager import (
    get_paper_path,
    move_all_pending_files_to_vectorize,
)
from app.utils.logger import get_logger
from app.utils.paper_delete import hard_delete_paper, mark_paper_failed
from app.utils.pdf_text import (
    ExtractedPaperText,
    extract_pdf_text,
    read_body_cache,
    read_translation_segments,
    write_body_cache,
)

router = APIRouter()
logger = get_logger(__name__)


def _safe_upload_filename(name: str) -> str:
    base = Path(name or "paper.pdf").name
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .")
    return stem or "paper.pdf"


def _guess_title_from_pdf(path: Path, fallback: str) -> str:
    try:
        reader = PdfReader(str(path))
        title = (reader.metadata or {}).get("/Title") if reader.metadata else None
        if title and str(title).strip():
            return str(title).strip()
    except Exception:
        pass
    return Path(fallback).stem.replace("_", " ").strip() or "手动导入文献"


def _paper_to_out(p: Paper) -> PaperOut:
    return PaperOut(
        id=p.id,
        title=p.title or "",
        authors=p.authors,
        abstract=p.abstract,
        doi=p.doi,
        arxiv_id=p.arxiv_id,
        url=p.url,
        source=p.source.value if p.source else None,
        local_path=p.local_path,
        status=p.status.value,
        relevance_score=p.relevance_score,
        analysis_summary=p.analysis_summary,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _read_translation_content(row: PaperTranslation | None) -> str | None:
    if row is None or not row.translation_path:
        return None
    path = Path(row.translation_path)
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def _translation_to_out(
    paper_id: str,
    row: PaperTranslation | None,
) -> PaperTranslationOut:
    content = _read_translation_content(row)
    if row is None:
        return PaperTranslationOut(
            paper_id=paper_id,
            status="pending",
            source_lang="auto",
            target_lang="zh",
            mode="free",
            content=None,
        )
    segments = None
    if row.status == PaperTranslationStatus.done:
        segments = read_translation_segments(row.paper_id, row.target_lang)
    return PaperTranslationOut(
        paper_id=paper_id,
        status=row.status.value,
        source_lang=row.source_lang,
        target_lang=row.target_lang,
        mode=row.mode.value,
        content=content,
        char_count=row.char_count,
        error_message=row.error_message,
        updated_at=row.updated_at,
        segments=segments,
    )


def _ensure_paper_text(paper: Paper) -> ExtractedPaperText:
    cached = read_body_cache(paper.id)
    if cached and cached.content.strip():
        return cached

    lp = (paper.local_path or "").strip()
    if not lp:
        raise HTTPException(status_code=404, detail="尚未下载 PDF，无法抽取正文")
    pdf_path = Path(lp)
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail="PDF 文件不存在")

    try:
        extracted = extract_pdf_text(pdf_path)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"正文抽取失败：{e}") from e
    write_body_cache(paper.id, extracted)
    return extracted


def _move_pending_to_vectorize_job(paper_id: str) -> None:
    """BackgroundTasks 同步入口：将 pending 下文件搬到 to_vectorize。"""
    move_all_pending_files_to_vectorize(paper_id)


async def _run_preprocess_and_vectorize(paper_id: str) -> None:
    # 第一步：预处理
    async with AsyncSessionLocal() as db:
        try:
            preprocess_agent = PreprocessAgent(db)
            task = await preprocess_agent.create_task(
                "preprocess", {"paper_id": paper_id}, paper_id
            )
            await db.commit()
            await preprocess_agent.execute(task)
            logger.info("[preprocess] 预处理完成 paper_id=%s", paper_id)
        except Exception as e:
            logger.error("[preprocess] 预处理失败 paper_id=%s: %s", paper_id, e)
            await mark_paper_failed(paper_id, f"preprocess: {e}")
            return

    # 第二步：向量化
    async with AsyncSessionLocal() as db:
        try:
            vectorize_agent = VectorizeAgent(db)
            task = await vectorize_agent.create_task(
                "vectorize", {"paper_id": paper_id}, paper_id
            )
            await db.commit()
            await vectorize_agent.execute(task)
            logger.info("向量化完成 paper_id=%s", paper_id)
        except Exception as e:
            logger.error("向量化失败 paper_id=%s: %s", paper_id, e)
            await mark_paper_failed(paper_id, f"vectorize: {e}")
            return

    # 第三步：图谱提取（可选）
    try:
        from app.agents.graph_agent import GraphAgent

        async with AsyncSessionLocal() as db:
            graph_agent = GraphAgent(db)
            task = await graph_agent.create_task(
                "graph", {"paper_id": paper_id}, paper_id
            )
            await db.commit()
            await graph_agent.execute(task)
            logger.info("[graph] 图谱提取完成 paper_id=%s", paper_id)
    except ImportError:
        return
    except Exception as e:
        logger.warning("图谱提取失败（不影响入库）paper_id=%s: %s", paper_id, e)


@router.get("/pending", response_model=list[PaperOut])
async def list_pending_review(
    session: AsyncSession = Depends(get_db),
) -> list[PaperOut]:
    """返回待定区文献（pending_review），按相关性降序。"""
    stmt = (
        select(Paper)
        .where(Paper.status == PaperStatus.pending_review)
        .order_by(Paper.relevance_score.desc().nulls_last(), Paper.created_at.desc())
    )
    result = await session.execute(stmt)
    rows = list(result.scalars().all())
    return [_paper_to_out(p) for p in rows]


@router.get("", response_model=PaperListResponse)
async def list_papers(
    session: AsyncSession = Depends(get_db),
    status: PaperStatus | None = Query(None, description="按状态过滤"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> PaperListResponse:
    """分页文献列表，支持按状态过滤。"""
    filters = []
    if status is not None:
        filters.append(Paper.status == status)
    count_stmt = select(func.count()).select_from(Paper)
    list_stmt = select(Paper).order_by(Paper.created_at.desc())
    if filters:
        count_stmt = count_stmt.where(*filters)
        list_stmt = list_stmt.where(*filters)
    total = int((await session.execute(count_stmt)).scalar_one())
    offset = (page - 1) * page_size
    list_stmt = list_stmt.offset(offset).limit(page_size)
    result = await session.execute(list_stmt)
    rows = list(result.scalars().all())
    return PaperListResponse(
        items=[_paper_to_out(p) for p in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/import", response_model=ImportPapersResponse)
async def import_papers(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    session: AsyncSession = Depends(get_db),
) -> ImportPapersResponse:
    """手动导入 PDF：后台预处理并向量化，供对话 RAG 检索。"""
    if not files:
        raise HTTPException(status_code=400, detail="请选择要导入的 PDF 文件")

    imported: list[Paper] = []
    for file in files:
        filename = _safe_upload_filename(file.filename or "paper.pdf")
        if not filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"{filename} 不是 PDF 文件")

        paper_id = str(uuid.uuid4())
        paper_dir = get_paper_path(paper_id)
        dest = paper_dir / "paper.pdf"
        try:
            content = await file.read()
            if not content:
                raise HTTPException(status_code=400, detail=f"{filename} 是空文件")
            # PDF magic bytes 校验：避免假 PDF（任意文本套 .pdf 后缀）入库后卡在
            # preprocessing 状态。SQLite 没有 ON DELETE CASCADE 兜底，事先拒掉成本最低。
            if not content[:5].startswith(b"%PDF-"):
                raise HTTPException(
                    status_code=400,
                    detail=f"{filename} 不是有效的 PDF 文件（缺少 %PDF- 文件头）",
                )
            dest.write_bytes(content)
        finally:
            await file.close()

        title = _guess_title_from_pdf(dest, filename)
        paper = Paper(
            id=paper_id,
            title=title,
            authors=json.dumps([], ensure_ascii=False),
            abstract="",
            source="manual",
            local_path=str(dest.resolve()),
            status=PaperStatus.preprocessing,
        )
        session.add(paper)
        imported.append(paper)

    await session.commit()
    for paper in imported:
        await session.refresh(paper)
        await enqueue_preprocess_vectorize(paper.id)
    return ImportPapersResponse(items=[_paper_to_out(p) for p in imported])


@router.get("/{paper_id}/pdf")
async def get_paper_pdf(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> FileResponse:
    """已下载文献的 PDF 文件流（用于前端预览）。"""
    result = await session.execute(select(Paper).where(Paper.id == paper_id))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    lp = (paper.local_path or "").strip()
    if not lp:
        raise HTTPException(status_code=404, detail="尚未下载 PDF")
    path = Path(lp)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="PDF 文件不存在")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename="paper.pdf",
    )


@router.get("/{paper_id}/text", response_model=PaperTextOut)
async def get_paper_text(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> PaperTextOut:
    """返回参考文献前正文；首次访问会从 PDF 抽取并缓存。"""
    result = await session.execute(select(Paper).where(Paper.id == paper_id))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    extracted = _ensure_paper_text(paper)
    if not extracted.content.strip():
        raise HTTPException(status_code=422, detail="未能从 PDF 中抽取到正文文本")
    return PaperTextOut(
        paper_id=paper.id,
        title=paper.title or "",
        content=extracted.content,
        char_count=extracted.char_count,
        has_references_truncated=extracted.has_references_truncated,
    )


@router.get("/{paper_id}/translation", response_model=PaperTranslationOut)
async def get_paper_translation(
    paper_id: str,
    target_lang: str = Query("zh", min_length=2, max_length=16),
    session: AsyncSession = Depends(get_db),
) -> PaperTranslationOut:
    """读取已保存的全文翻译。"""
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    result = await session.execute(
        select(PaperTranslation).where(
            PaperTranslation.paper_id == paper_id,
            PaperTranslation.target_lang == target_lang,
        )
    )
    return _translation_to_out(paper_id, result.scalar_one_or_none())


@router.get("/{paper_id}/tasks", response_model=TaskListResponse)
async def list_paper_tasks(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
    limit: int = Query(15, ge=1, le=50),
) -> TaskListResponse:
    """某篇文献关联的后台任务（按创建时间降序）。"""
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    result = await session.execute(
        select(AgentTask)
        .where(AgentTask.related_paper_id == paper_id)
        .order_by(AgentTask.created_at.desc())
        .limit(limit)
    )
    rows = list(result.scalars().all())
    return TaskListResponse(
        items=[
            TaskOut(
                id=t.id,
                task_type=t.task_type.value,
                status=t.status.value,
                input_data=t.input_data,
                output_data=t.output_data,
                error_message=t.error_message,
                related_paper_id=t.related_paper_id,
                created_at=t.created_at,
                started_at=t.started_at,
                finished_at=t.finished_at,
            )
            for t in rows
        ]
    )


@router.get("/{paper_id}", response_model=PaperOut)
async def get_paper(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
) -> PaperOut:
    """单篇文献详情。"""
    result = await session.execute(select(Paper).where(Paper.id == paper_id))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    return _paper_to_out(paper)


@router.patch("/{paper_id}/status", response_model=PaperOut)
async def patch_paper_status(
    paper_id: str,
    body: PaperStatusPatchBody,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> PaperOut:
    """
    更新文献状态；待定区确认（pending_review→preprocessing）时异步搬迁 pending 文件至 to_vectorize。
    """
    result = await session.execute(select(Paper).where(Paper.id == paper_id))
    paper = result.scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")

    prev = paper.status
    paper.status = body.status
    paper.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(paper)

    if prev == PaperStatus.pending_review and body.status == PaperStatus.preprocessing:
        background_tasks.add_task(_move_pending_to_vectorize_job, paper_id)
    if body.status == PaperStatus.preprocessing:
        await enqueue_preprocess_vectorize(paper_id)

    return _paper_to_out(paper)


@router.post("/admin/fix-stuck")
async def fix_stuck_preprocessing(
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    stmt = select(Paper.id).where(Paper.status == PaperStatus.preprocessing)
    result = await session.execute(stmt)
    paper_ids = [row[0] for row in result.all()]
    for pid in paper_ids:
        await enqueue_preprocess_vectorize(pid)
    return {"triggered": len(paper_ids), "paper_ids": paper_ids}


@router.post("/admin/sweep-orphan-vectors")
async def sweep_orphan_vectors(
    session: AsyncSession = Depends(get_db),
    dry_run: bool = Query(True, description="True 时只报告不删；False 才真删"),
) -> dict[str, object]:
    """清理 Qdrant 里 paper_id 已不在 papers 表的孤儿 chunks。
    场景：早期手动绕过 hard_delete_paper 用 raw SQL 删行 → vector 没跟着清。
    """
    from qdrant_client import AsyncQdrantClient

    from app.config import get_settings
    from app.rag.vector_store import VectorStore

    db_ids = set(row[0] for row in (await session.execute(select(Paper.id))).all())

    client = AsyncQdrantClient(url=get_settings().QDRANT_URL)
    try:
        cols = await client.get_collections()
        chunk_collections = [c.name for c in cols.collections if "chunks" in c.name]

        report: dict[str, object] = {"dry_run": dry_run, "collections": []}
        total_deleted = 0
        for coll in chunk_collections:
            info = await client.get_collection(coll)
            qdrant_ids: set[str] = set()
            offset = None
            while True:
                points, offset = await client.scroll(
                    collection_name=coll,
                    limit=1000,
                    offset=offset,
                    with_payload=True,
                )
                for p in points:
                    pid = (p.payload or {}).get("paper_id")
                    if pid:
                        qdrant_ids.add(pid)
                if offset is None:
                    break
            orphans = sorted(qdrant_ids - db_ids)
            deleted_here = 0
            if orphans and not dry_run:
                store = VectorStore(collection=coll)
                for pid in orphans:
                    try:
                        await store.delete_by_paper_id(pid)
                        deleted_here += 1
                    except Exception as e:
                        logger.warning(
                            "[sweep] failed to delete paper=%s coll=%s: %s",
                            pid,
                            coll,
                            e,
                        )
                await store.close()
            total_deleted += deleted_here
            report["collections"].append(
                {
                    "name": coll,
                    "points_total": info.points_count,
                    "unique_paper_ids": len(qdrant_ids),
                    "orphan_count": len(orphans),
                    "orphans": orphans[:50],
                    "deleted": deleted_here,
                }
            )
        report["total_orphans_deleted"] = total_deleted
        return report
    finally:
        await client.close()


@router.delete("/{paper_id}", response_model=DeletePaperResponse)
async def delete_paper(
    paper_id: str,
    session: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),  # auth gate (IDOR hardening)
) -> DeletePaperResponse:
    """硬删除任意状态文献，并清理对应本地目录与向量。"""
    out = await hard_delete_paper(session, paper_id)
    if not out.get("ok"):
        raise HTTPException(status_code=404, detail="文献不存在")
    return DeletePaperResponse(success=True)
