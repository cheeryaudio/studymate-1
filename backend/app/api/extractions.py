# 结构化抽取表 REST + 核心抽取逻辑（Elicit 式综述矩阵）。
# 模式参考 translate.py：POST 入队立即返回 running，worker 跑完写库，前端轮询 GET。
from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, llm_is_ready
from app.database import AsyncSessionLocal, get_db
from app.models.paper import Paper
from app.models.paper_extraction import (
    ExtractionCell,
    ExtractionStatus,
    ExtractionTable,
)
from app.providers import get_llm_provider
from app.providers.base import ProviderError
from app.rag.retriever import Retriever
from app.schemas.extractions import (
    AddColumnBody,
    CellOut,
    CreateExtractionBody,
    ExtractionTableListItem,
    ExtractionTableOut,
)
from app.utils.logger import get_logger
from app.utils.pdf_text import read_body_cache

router = APIRouter()
logger = get_logger(__name__)

# 单格抽取的检索/并发参数（getattr 取设置，缺省走默认，避免改 config schema）。
_TOP_K = 6  # 每格召回的片段数
_EVIDENCE_K = 3  # 落库保留的证据片段数
_BODY_FALLBACK_CHARS = 6000  # 未向量化时退回正文缓存的截断长度
_NOT_FOUND = "未提及"


def _concurrency() -> int:
    return max(1, int(getattr(get_settings(), "EXTRACT_MAX_CONCURRENCY", 3) or 3))


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return s or "col"


def _normalize_columns(
    specs: list, existing_keys: set[str] | None = None
) -> list[dict]:
    """把 ColumnSpec 列表规整为 [{key, name, prompt}]，key 缺省按 name 生成且去重。"""
    used = set(existing_keys or set())
    out: list[dict] = []
    for spec in specs:
        name = (spec.name or "").strip()
        prompt = (spec.prompt or "").strip()
        if not name or not prompt:
            continue
        key = (spec.key or "").strip() or _slugify(name)
        base = key
        i = 2
        while key in used:
            key = f"{base}_{i}"
            i += 1
        used.add(key)
        out.append({"key": key, "name": name, "prompt": prompt})
    return out


# ---------------- 核心抽取 ----------------

_SYS_PROMPT = (
    "你是严谨的科研文献信息抽取助手。请仅依据下面提供的【文献片段】，回答指定的抽取项。"
    "只输出简洁结论（数值、短语或一两句话），不要解释、不要复述题目、不要标注来源。"
    f"若片段中找不到相关信息，只回答「{_NOT_FOUND}」。"
)


async def _extract_value(paper_id: str, column_prompt: str) -> tuple[str, list[dict]]:
    """对单篇论文按一列抽取：检索 grounding 片段 → LLM 输出结论 + 证据片段。"""
    rows: list[dict] = []
    try:
        # min_score=0：已限定单篇，取 rerank 后的 top 片段即可，不套用 chat 的高门槛
        # （那个门槛是按向量相似度标定的，rerank 分数在另一量纲会被误杀）。
        rows = await Retriever().retrieve(
            column_prompt, top_k=_TOP_K, filter_paper_ids=[paper_id], min_score=0.0
        )
    except Exception as e:
        logger.warning("[extract] 检索失败 paper=%s：%s", paper_id, e)

    if rows:
        context = "\n\n".join(
            f"[{i + 1}] {r.get('text', '')!s}" for i, r in enumerate(rows)
        )
        evidence = [
            {
                "text": str(r.get("text", "")),
                "paper_id": str(r.get("paper_id", paper_id)),
                "score": float(r.get("score", 0.0)),
            }
            for r in rows[:_EVIDENCE_K]
        ]
    else:
        # 未向量化 / 检索为空：退回正文缓存截断
        cached = read_body_cache(paper_id)
        body = (cached.content if cached else "") or ""
        if not body.strip():
            return _NOT_FOUND, []
        context = body[:_BODY_FALLBACK_CHARS]
        evidence = []

    msgs = [
        {"role": "system", "content": _SYS_PROMPT},
        {
            "role": "user",
            "content": f"抽取项：{column_prompt}\n\n【文献片段】\n{context}",
        },
    ]
    llm = get_llm_provider()
    value = (await llm.chat(msgs)).strip()
    return value or _NOT_FOUND, evidence


async def _ensure_cells(
    session: AsyncSession, table: ExtractionTable
) -> list[ExtractionCell]:
    """为 表的 论文 × 列 笛卡尔积补齐缺失的 pending 单元格，返回全部单元格。"""
    existing = (
        (
            await session.execute(
                select(ExtractionCell).where(ExtractionCell.table_id == table.id)
            )
        )
        .scalars()
        .all()
    )
    have = {(c.paper_id, c.column_key) for c in existing}
    col_keys = [c["key"] for c in (table.columns or [])]
    for pid in table.paper_ids or []:
        for ck in col_keys:
            if (pid, ck) not in have:
                cell = ExtractionCell(
                    table_id=table.id,
                    paper_id=pid,
                    column_key=ck,
                    status=ExtractionStatus.pending,
                )
                session.add(cell)
                existing.append(cell)
    await session.flush()
    return list(existing)


async def perform_extraction(table_id: str, *, only_failed: bool = False) -> None:
    """抽取核心（worker / 后台调用）。自管 session；逐格并发抽取并增量落盘，
    便于前端轮询进度。失败只标记单元格，不抛。"""
    async with AsyncSessionLocal() as session:
        table = await session.get(ExtractionTable, table_id)
        if table is None:
            logger.warning("[extract] 抽取表不存在：%s", table_id)
            return

        if not llm_is_ready(get_settings()):
            table.status = ExtractionStatus.failed
            table.error_message = (
                "LLM 未就绪：请先在设置中配置模型 API Key / Base URL。"
            )
            table.updated_at = datetime.now(UTC)
            await session.commit()
            return

        table.status = ExtractionStatus.running
        table.error_message = None
        table.updated_at = datetime.now(UTC)
        await session.commit()

        cells = await _ensure_cells(session, table)
        col_prompt = {c["key"]: c["prompt"] for c in (table.columns or [])}
        targets = [
            c
            for c in cells
            if c.column_key in col_prompt
            and (not only_failed or c.status != ExtractionStatus.done)
        ]
        await session.commit()

        sem = asyncio.Semaphore(_concurrency())

        async def _work(cell: ExtractionCell):
            async with sem:
                try:
                    value, evidence = await _extract_value(
                        cell.paper_id, col_prompt[cell.column_key]
                    )
                    return cell, value, evidence, None
                except ProviderError as e:
                    return cell, None, None, f"LLM 调用失败：{e}"
                except Exception as e:
                    return cell, None, None, str(e)

        tasks = [asyncio.create_task(_work(c)) for c in targets]
        n_failed = 0
        # 单一消费协程串行落盘（session 不并发）；并发只发生在 _work 的检索/LLM 调用。
        for fut in asyncio.as_completed(tasks):
            cell, value, evidence, err = await fut
            if err:
                cell.status = ExtractionStatus.failed
                cell.error_message = err
                n_failed += 1
            else:
                cell.value = value
                cell.evidence = evidence
                cell.status = ExtractionStatus.done
                cell.error_message = None
            cell.updated_at = datetime.now(UTC)
            await session.commit()

        if n_failed == 0:
            table.status = ExtractionStatus.done
        elif n_failed == len(targets):
            table.status = ExtractionStatus.failed
            table.error_message = "全部单元格抽取失败"
        else:
            table.status = ExtractionStatus.partial
            table.error_message = f"{n_failed}/{len(targets)} 个单元格失败，可重试"
        table.updated_at = datetime.now(UTC)
        await session.commit()
        logger.info(
            "[extract] 抽取表 %s 完成：%s 格，失败 %s",
            table_id,
            len(targets),
            n_failed,
        )


# ---------------- REST ----------------


async def _table_out(
    session: AsyncSession, table: ExtractionTable
) -> ExtractionTableOut:
    cells = (
        (
            await session.execute(
                select(ExtractionCell).where(ExtractionCell.table_id == table.id)
            )
        )
        .scalars()
        .all()
    )
    done = sum(1 for c in cells if c.status == ExtractionStatus.done)
    failed = sum(1 for c in cells if c.status == ExtractionStatus.failed)
    return ExtractionTableOut(
        id=table.id,
        name=table.name,
        paper_ids=list(table.paper_ids or []),
        columns=list(table.columns or []),
        status=table.status.value,
        error_message=table.error_message,
        created_at=table.created_at,
        updated_at=table.updated_at,
        cells_total=len(cells),
        cells_done=done,
        cells_failed=failed,
        cells=[
            CellOut(
                paper_id=c.paper_id,
                column_key=c.column_key,
                value=c.value,
                evidence=c.evidence,
                status=c.status.value,
                error_message=c.error_message,
                updated_at=c.updated_at,
            )
            for c in cells
        ],
    )


@router.get("", response_model=list[ExtractionTableListItem])
async def list_extractions(session: AsyncSession = Depends(get_db)):
    rows = (
        (
            await session.execute(
                select(ExtractionTable).order_by(ExtractionTable.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        ExtractionTableListItem(
            id=t.id,
            name=t.name,
            paper_count=len(t.paper_ids or []),
            column_count=len(t.columns or []),
            status=t.status.value,
            error_message=t.error_message,
            created_at=t.created_at,
            updated_at=t.updated_at,
        )
        for t in rows
    ]


@router.post("", response_model=ExtractionTableOut)
async def create_extraction(
    body: CreateExtractionBody, session: AsyncSession = Depends(get_db)
):
    # 校验论文存在
    found = (
        (await session.execute(select(Paper.id).where(Paper.id.in_(body.paper_ids))))
        .scalars()
        .all()
    )
    found_set = set(found)
    paper_ids = [pid for pid in body.paper_ids if pid in found_set]
    if not paper_ids:
        raise HTTPException(status_code=404, detail="未找到任何有效文献")

    columns = _normalize_columns(body.columns)
    if not columns:
        raise HTTPException(
            status_code=400, detail="至少需要一个有效列（含名称与抽取要求）"
        )

    table = ExtractionTable(
        name=body.name.strip() or "未命名抽取表",
        paper_ids=paper_ids,
        columns=columns,
        status=ExtractionStatus.running,
    )
    session.add(table)
    await session.commit()
    await session.refresh(table)

    from app.queue import enqueue_extraction

    await enqueue_extraction(table.id)
    return await _table_out(session, table)


@router.get("/{table_id}", response_model=ExtractionTableOut)
async def get_extraction(table_id: str, session: AsyncSession = Depends(get_db)):
    table = await session.get(ExtractionTable, table_id)
    if table is None:
        raise HTTPException(status_code=404, detail="抽取表不存在")
    return await _table_out(session, table)


@router.post("/{table_id}/columns", response_model=ExtractionTableOut)
async def add_column(
    table_id: str, body: AddColumnBody, session: AsyncSession = Depends(get_db)
):
    """新增一列：只对新列 × 各论文抽取（不重跑已有列）。"""
    table = await session.get(ExtractionTable, table_id)
    if table is None:
        raise HTTPException(status_code=404, detail="抽取表不存在")
    existing_keys = {c["key"] for c in (table.columns or [])}
    new_cols = _normalize_columns([body], existing_keys=existing_keys)
    if not new_cols:
        raise HTTPException(status_code=400, detail="列名称与抽取要求不能为空")
    table.columns = list(table.columns or []) + new_cols
    table.status = ExtractionStatus.running
    table.updated_at = datetime.now(UTC)
    await session.commit()

    from app.queue import enqueue_extraction

    # only_failed=True：只补尚未 done 的格子（即新列），已有列结果保留
    await enqueue_extraction(table.id, only_failed=True)
    return await _table_out(session, table)


@router.post("/{table_id}/rerun", response_model=ExtractionTableOut)
async def rerun_extraction(table_id: str, session: AsyncSession = Depends(get_db)):
    """重跑失败/未完成的单元格。"""
    table = await session.get(ExtractionTable, table_id)
    if table is None:
        raise HTTPException(status_code=404, detail="抽取表不存在")
    table.status = ExtractionStatus.running
    table.error_message = None
    table.updated_at = datetime.now(UTC)
    await session.commit()

    from app.queue import enqueue_extraction

    await enqueue_extraction(table.id, only_failed=True)
    return await _table_out(session, table)


@router.delete("/{table_id}")
async def delete_extraction(table_id: str, session: AsyncSession = Depends(get_db)):
    table = await session.get(ExtractionTable, table_id)
    if table is None:
        raise HTTPException(status_code=404, detail="抽取表不存在")
    await session.execute(
        delete(ExtractionCell).where(ExtractionCell.table_id == table_id)
    )
    await session.delete(table)
    await session.commit()
    return {"ok": True, "id": table_id}
