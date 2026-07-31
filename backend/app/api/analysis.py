# 研究分析 REST + 核心（P2）：观点共识度量（Consensus 式）/ 研究空白检测（SciSpace 式）。
# 库/问题级、异步 job + 轮询（mimo 推理慢，避免阻塞请求被 Cloudflare 判超时）。
from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, llm_is_ready
from app.database import AsyncSessionLocal, get_db
from app.models.analysis_run import AnalysisKind, AnalysisRun, AnalysisStatus
from app.providers import get_llm_provider
from app.rag.library_helpers import enrich_rag_sources, load_vectorized_library_digest
from app.rag.library_rag import gather_library_rows
from app.schemas.analysis import AnalysisCreateBody, AnalysisOut
from app.utils.logger import get_logger

router = APIRouter()
logger = get_logger(__name__)

_STANCE_MAP = {
    "support": "support",
    "支持": "support",
    "oppose": "oppose",
    "反对": "oppose",
    "neutral": "neutral",
    "中立": "neutral",
    "mixed": "neutral",
    "unclear": "unclear",
    "未明确": "unclear",
    "不相关": "unclear",
}


def _extract_json(raw: str):
    clean = re.sub(r"```json|```", "", raw or "").strip()
    m = re.search(r"\{[\s\S]*\}", clean)
    return json.loads(m.group(0) if m else clean)


async def _run_consensus(session: AsyncSession, run: AnalysisRun) -> dict:
    question = run.query.strip()
    rows, _fb, _stats, _report, _focus = await gather_library_rows(
        session, question, top_k=12, strategy="vector"
    )
    rows = await enrich_rag_sources(session, rows)
    if not rows:
        return {
            "meter": {"support": 0, "oppose": 0, "neutral": 0, "unclear": 0},
            "summary": "本地库未检索到与该问题相关的文献。",
            "papers": [],
        }

    # 按文献分组上下文
    by_paper: dict[str, dict] = {}
    for r in rows:
        pid = str(r.get("paper_id") or "")
        if not pid:
            continue
        g = by_paper.setdefault(pid, {"title": str(r.get("title") or ""), "chunks": []})
        if len(g["chunks"]) < 3:
            g["chunks"].append(str(r.get("text") or "")[:500])
    ctx = "\n\n".join(
        f"[文献 {pid}]《{g['title']}》\n" + "\n".join(g["chunks"])
        for pid, g in by_paper.items()
    )

    sys = (
        "你在做研究观点共识分析。给定一个研究问题与若干文献片段（按文献分组）。"
        "判断每篇文献对该问题的立场：support(支持)/oppose(反对)/neutral(中立或混合)/unclear(未明确涉及)。"
        "只依据给定片段，勿臆测。只输出 JSON："
        '{"summary":"一句话总体共识","papers":[{"paper_id":"...","stance":"support|oppose|neutral|unclear","reason":"一句依据"}]}。'
    )
    llm = get_llm_provider()
    raw = await llm.chat(
        [
            {"role": "system", "content": sys},
            {"role": "user", "content": f"研究问题：{question}\n\n文献片段：\n{ctx}"},
        ],
        temperature=0.2,
    )
    data = _extract_json(raw)
    title_map = {pid: g["title"] for pid, g in by_paper.items()}
    meter = {"support": 0, "oppose": 0, "neutral": 0, "unclear": 0}
    papers = []
    for it in data.get("papers") or []:
        if not isinstance(it, dict):
            continue
        pid = str(it.get("paper_id") or "")
        stance = _STANCE_MAP.get(str(it.get("stance") or "").strip().lower(), "unclear")
        meter[stance] += 1
        papers.append(
            {
                "paper_id": pid,
                "title": title_map.get(pid, ""),
                "stance": stance,
                "reason": str(it.get("reason") or "").strip(),
            }
        )
    return {
        "meter": meter,
        "summary": str(data.get("summary") or "").strip(),
        "papers": papers,
    }


async def _run_gap(session: AsyncSession, run: AnalysisRun) -> dict:
    digest = await load_vectorized_library_digest(session)
    if not digest or not digest.strip():
        return {"summary": "文献库尚无已向量化文献，无法分析研究空白。", "gaps": []}
    focus = run.query.strip()
    focus_line = f"\n请特别围绕主题「{focus}」聚焦。" if focus else ""
    sys = (
        "你在帮研究者发现研究空白（research gap）。基于下面文献库概览，指出 3-6 个"
        "尚未充分研究、值得探索的方向。每个含简短标题 + 2-3 句说明（为何是空白、可做什么）。"
        "只依据概览内容合理推断，不要编造具体论文。只输出 JSON："
        '{"summary":"一句话总览","gaps":[{"title":"方向标题","detail":"说明"}]}。'
        + focus_line
    )
    llm = get_llm_provider()
    raw = await llm.chat(
        [
            {"role": "system", "content": sys},
            {"role": "user", "content": f"文献库概览：\n{digest[:12000]}"},
        ],
        temperature=0.5,
    )
    data = _extract_json(raw)
    gaps = [
        {
            "title": str(g.get("title") or "").strip(),
            "detail": str(g.get("detail") or "").strip(),
        }
        for g in (data.get("gaps") or [])
        if isinstance(g, dict) and str(g.get("title") or "").strip()
    ]
    return {"summary": str(data.get("summary") or "").strip(), "gaps": gaps}


async def perform_analysis(run_id: str) -> None:
    async with AsyncSessionLocal() as session:
        run = await session.get(AnalysisRun, run_id)
        if run is None:
            return
        if not llm_is_ready(get_settings()):
            run.status = AnalysisStatus.failed
            run.error_message = "LLM 未就绪"
            run.updated_at = datetime.now(UTC)
            await session.commit()
            return
        run.status = AnalysisStatus.running
        run.error_message = None
        run.updated_at = datetime.now(UTC)
        await session.commit()
        try:
            if run.kind == AnalysisKind.consensus:
                result = await _run_consensus(session, run)
            else:
                result = await _run_gap(session, run)
            run.result = result
            run.status = AnalysisStatus.done
            run.updated_at = datetime.now(UTC)
            await session.commit()
            logger.info("[analysis] run=%s kind=%s 完成", run_id, run.kind.value)
        except Exception as e:
            run.status = AnalysisStatus.failed
            run.error_message = str(e)
            run.updated_at = datetime.now(UTC)
            await session.commit()
            logger.warning("[analysis] run=%s 失败：%s", run_id, e)


def _out(run: AnalysisRun) -> AnalysisOut:
    return AnalysisOut(
        id=run.id,
        kind=run.kind.value,
        query=run.query,
        status=run.status.value,
        result=run.result,
        error_message=run.error_message,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


@router.post("", response_model=AnalysisOut)
async def create_analysis(
    body: AnalysisCreateBody, session: AsyncSession = Depends(get_db)
):
    try:
        kind = AnalysisKind(body.kind)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"未知分析类型：{body.kind}")
    if kind == AnalysisKind.consensus and not body.query.strip():
        raise HTTPException(status_code=400, detail="共识分析需要一个研究问题")
    run = AnalysisRun(
        kind=kind,
        query=(body.query or "").strip(),
        topic_id=(body.topic_id or None),
        status=AnalysisStatus.running,
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)

    from app.queue import enqueue_analysis

    await enqueue_analysis(run.id)
    return _out(run)


@router.get("/{run_id}", response_model=AnalysisOut)
async def get_analysis(run_id: str, session: AsyncSession = Depends(get_db)):
    run = await session.get(AnalysisRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    return _out(run)


@router.get("", response_model=list[AnalysisOut])
async def list_analysis(
    kind: str | None = Query(None), session: AsyncSession = Depends(get_db)
):
    stmt = select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(30)
    if kind:
        try:
            stmt = stmt.where(AnalysisRun.kind == AnalysisKind(kind))
        except ValueError:
            raise HTTPException(status_code=400, detail=f"未知分析类型：{kind}")
    rows = (await session.execute(stmt)).scalars().all()
    return [_out(r) for r in rows]
