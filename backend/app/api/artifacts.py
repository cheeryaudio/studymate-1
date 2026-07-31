# 论文衍生学习产物 REST + 核心（P1-4 续）：思维导图 / 闪卡 / 测验。
# 统一一张 paper_artifacts 表 + 一个 job，按 kind 分发 prompt 与解析。
# 模式同 podcast：POST 入队返回 running，worker 跑完写库，前端轮询。
from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, llm_is_ready
from app.database import AsyncSessionLocal, get_db
from app.models.paper import Paper
from app.models.paper_artifact import ArtifactKind, ArtifactStatus, PaperArtifact
from app.providers import get_llm_provider
from app.providers.base import ProviderError
from app.schemas.artifacts import ArtifactOut
from app.utils.logger import get_logger
from app.utils.pdf_text import read_body_cache

router = APIRouter()
logger = get_logger(__name__)

_BODY_CHARS = 9000

_PROMPTS: dict[ArtifactKind, str] = {
    ArtifactKind.mindmap: (
        "把这篇论文梳理成一张思维导图。只输出 JSON 树，形如 "
        '{"title":"根主题","children":[{"title":"分支","children":[{"title":"要点"}]}]}。'
        "根为论文核心主题；2-3 层；每个标题简短（≤20字）；覆盖研究问题、方法、发现、意义/局限。"
        "只输出 JSON，不要解释。"
    ),
    ArtifactKind.flashcards: (
        "基于这篇论文生成 8-12 张学习闪卡。只输出 JSON 数组，每项 "
        '{"front":"问题/概念","back":"答案/解释"}。front 简短，back 1-3 句。'
        "覆盖核心概念、方法、关键结论。只输出 JSON，不要解释。"
    ),
    ArtifactKind.quiz: (
        "基于这篇论文出 5-8 道单选测验题。只输出 JSON 数组，每项 "
        '{"question":"题干","options":["A","B","C","D"],"answer":正确选项下标(0-3),"explanation":"解析"}。'
        "题目考查对论文的理解。只输出 JSON，不要解释。"
    ),
}


def _extract_json(raw: str):
    clean = re.sub(r"```json|```", "", raw or "").strip()
    for pat in (r"\{[\s\S]*\}", r"\[[\s\S]*\]"):
        m = re.search(pat, clean)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                continue
    return json.loads(clean)


def _parse_mindmap(data) -> dict:
    def norm(node, depth=0):
        if not isinstance(node, dict):
            return None
        title = str(node.get("title") or node.get("name") or "").strip()
        if not title:
            return None
        out = {"title": title[:60]}
        if depth < 3:
            kids = [norm(c, depth + 1) for c in (node.get("children") or [])]
            kids = [k for k in kids if k]
            if kids:
                out["children"] = kids[:8]
        return out

    root = norm(data)
    if not root:
        raise ProviderError("思维导图解析失败")
    return root


def _parse_flashcards(data) -> list[dict]:
    if not isinstance(data, list):
        raise ProviderError("闪卡解析失败")
    out = []
    for it in data:
        if not isinstance(it, dict):
            continue
        front = str(it.get("front") or "").strip()
        back = str(it.get("back") or "").strip()
        if front and back:
            out.append({"front": front, "back": back})
    if not out:
        raise ProviderError("闪卡为空")
    return out


def _parse_quiz(data) -> list[dict]:
    if not isinstance(data, list):
        raise ProviderError("测验解析失败")
    out = []
    for it in data:
        if not isinstance(it, dict):
            continue
        q = str(it.get("question") or "").strip()
        opts = [str(o).strip() for o in (it.get("options") or []) if str(o).strip()]
        try:
            ans = int(it.get("answer"))
        except (TypeError, ValueError):
            continue
        if q and len(opts) >= 2 and 0 <= ans < len(opts):
            out.append(
                {
                    "question": q,
                    "options": opts,
                    "answer": ans,
                    "explanation": str(it.get("explanation") or "").strip(),
                }
            )
    if not out:
        raise ProviderError("测验为空")
    return out


_PARSERS = {
    ArtifactKind.mindmap: _parse_mindmap,
    ArtifactKind.flashcards: _parse_flashcards,
    ArtifactKind.quiz: _parse_quiz,
}


async def perform_artifact(paper_id: str, kind_value: str) -> None:
    kind = ArtifactKind(kind_value)
    async with AsyncSessionLocal() as session:
        paper = await session.get(Paper, paper_id)
        if paper is None:
            logger.warning("[artifact] 文献不存在：%s", paper_id)
            return
        row = await _get_or_create(session, paper_id, kind)

        if not llm_is_ready(get_settings()):
            await _fail(session, row, "LLM 未就绪")
            return
        cached = read_body_cache(paper_id)
        body = (cached.content if cached else "") or ""
        if not body.strip():
            await _fail(session, row, "无正文（请先下载并预处理该文献）")
            return

        row.status = ArtifactStatus.running
        row.error_message = None
        row.updated_at = datetime.now(UTC)
        await session.commit()

        try:
            llm = get_llm_provider()
            user = f"论文标题：{(paper.title or '').strip()}\n\n正文（节选）：\n{body[:_BODY_CHARS]}"
            raw = await llm.chat(
                [
                    {"role": "system", "content": _PROMPTS[kind]},
                    {"role": "user", "content": user},
                ],
                temperature=0.4,
            )
            content = _PARSERS[kind](_extract_json(raw))
            row.content = content
            row.status = ArtifactStatus.done
            row.error_message = None
            row.updated_at = datetime.now(UTC)
            await session.commit()
            logger.info("[artifact] paper=%s kind=%s 完成", paper_id, kind.value)
        except Exception as e:
            await _fail(session, row, str(e))


async def _fail(session: AsyncSession, row: PaperArtifact, msg: str) -> None:
    row.status = ArtifactStatus.failed
    row.error_message = msg
    row.updated_at = datetime.now(UTC)
    await session.commit()
    logger.warning(
        "[artifact] paper=%s kind=%s 失败：%s", row.paper_id, row.kind.value, msg
    )


async def _get_or_create(
    session: AsyncSession, paper_id: str, kind: ArtifactKind
) -> PaperArtifact:
    row = (
        await session.execute(
            select(PaperArtifact).where(
                PaperArtifact.paper_id == paper_id, PaperArtifact.kind == kind
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = PaperArtifact(paper_id=paper_id, kind=kind, status=ArtifactStatus.pending)
        session.add(row)
        await session.flush()
    return row


def _out(row: PaperArtifact) -> ArtifactOut:
    return ArtifactOut(
        paper_id=row.paper_id,
        kind=row.kind.value,
        status=row.status.value,
        content=row.content,
        error_message=row.error_message,
        updated_at=row.updated_at,
    )


def _validate_kind(kind: str) -> str:
    try:
        ArtifactKind(kind)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"未知产物类型：{kind}")
    return kind


@router.get("/papers/{paper_id}/{kind}", response_model=ArtifactOut)
async def get_artifact(
    paper_id: str, kind: str, session: AsyncSession = Depends(get_db)
):
    _validate_kind(kind)
    row = (
        await session.execute(
            select(PaperArtifact).where(
                PaperArtifact.paper_id == paper_id,
                PaperArtifact.kind == ArtifactKind(kind),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="尚未生成")
    return _out(row)


@router.post("/papers/{paper_id}/{kind}", response_model=ArtifactOut)
async def create_artifact(
    paper_id: str,
    kind: str,
    force: bool = False,
    session: AsyncSession = Depends(get_db),
):
    _validate_kind(kind)
    paper = await session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")
    row = await _get_or_create(session, paper_id, ArtifactKind(kind))
    if row.status == ArtifactStatus.done and row.content and not force:
        return _out(row)
    row.status = ArtifactStatus.running
    row.error_message = None
    row.updated_at = datetime.now(UTC)
    await session.commit()

    from app.queue import enqueue_artifact

    await enqueue_artifact(paper_id, kind)
    return _out(row)
