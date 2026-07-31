from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, get_db
from app.models.paper import Paper
from app.models.paper_translation import (
    PaperTranslation,
    PaperTranslationMode,
    PaperTranslationStatus,
)
from app.providers.base import ProviderError
from app.providers.translation import translate_text
from app.schemas.papers import PaperTranslationOut
from app.schemas.translate import (
    TranslateFullBody,
    TranslateSelectionBody,
    TranslateSelectionOut,
)
from app.utils.logger import get_logger
from app.utils.pdf_text import (
    ExtractedPaperText,
    build_translation_segments,
    extract_pdf_text,
    paper_body_path,
    read_body_cache,
    read_translation_segments,
    strip_urls_emails,
    translation_partial_path,
    translation_path,
    write_body_cache,
    write_translation_segments,
)

router = APIRouter()
logger = get_logger(__name__)

# 单块翻译重试：瞬时连接抖动（"All connection attempts failed" / 超时 / 5xx）重试几次；
# 但语言不支持这类是用户输入问题，不该重试。
_CHUNK_RETRY_ATTEMPTS = 3
_CHUNK_RETRY_BACKOFF = 1.5  # 秒；第 n 次失败后 sleep n * backoff
_NON_RETRYABLE_MARKERS = (
    "not valid",
    "is invalid",
    "target language",
    "source language",
)


def _is_retryable(err: Exception) -> bool:
    msg = str(err).lower()
    return not any(m in msg for m in _NON_RETRYABLE_MARKERS)


async def _translate_chunk_with_retry(
    chunk: str, *, mode: str, source_lang: str, target_lang: str
) -> str:
    """翻一个分块，瞬断自动重试 _CHUNK_RETRY_ATTEMPTS 次（带退避）。"""
    last: Exception | None = None
    for attempt in range(1, _CHUNK_RETRY_ATTEMPTS + 1):
        try:
            return await translate_text(
                chunk, mode=mode, source_lang=source_lang, target_lang=target_lang
            )
        except ProviderError as e:
            last = e
            if not _is_retryable(e) or attempt == _CHUNK_RETRY_ATTEMPTS:
                raise
            logger.warning(
                "[translate] 分块翻译失败，重试 %s/%s：%s",
                attempt,
                _CHUNK_RETRY_ATTEMPTS,
                e,
            )
            await asyncio.sleep(attempt * _CHUNK_RETRY_BACKOFF)
    assert last is not None  # for type checkers; 上面循环必定 raise 或 return
    raise last


def _body_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_partial(
    paper_id: str, target_lang: str, *, source_hash: str, mode: str
) -> list[str]:
    """读已翻好的分块；source_hash / mode 不一致则视为失效，从头来。"""
    p = translation_partial_path(paper_id, target_lang)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    if (
        not isinstance(data, dict)
        or data.get("source_hash") != source_hash
        or data.get("mode") != mode
    ):
        return []
    chunks = data.get("chunks")
    if not isinstance(chunks, list) or not all(isinstance(c, str) for c in chunks):
        return []
    return chunks


def _save_partial(
    paper_id: str,
    target_lang: str,
    *,
    source_hash: str,
    mode: str,
    chunks: list[str],
    total: int,
) -> None:
    """原子写续翻进度（写 tmp 再 rename），避免半截文件。"""
    p = translation_partial_path(paper_id, target_lang)
    payload = {
        "source_hash": source_hash,
        "mode": mode,
        "target_lang": target_lang,
        "done": len(chunks),
        "total": total,
        "chunks": chunks,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _clear_partial(paper_id: str, target_lang: str) -> None:
    try:
        translation_partial_path(paper_id, target_lang).unlink(missing_ok=True)
    except OSError:
        pass


def _read_translation(path: str | None) -> str | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    return p.read_text(encoding="utf-8")


def _translation_out(row: PaperTranslation) -> PaperTranslationOut:
    segments = None
    if row.status == PaperTranslationStatus.done:
        segments = read_translation_segments(row.paper_id, row.target_lang)
    return PaperTranslationOut(
        paper_id=row.paper_id,
        status=row.status.value,
        source_lang=row.source_lang,
        target_lang=row.target_lang,
        mode=row.mode.value,
        content=_read_translation(row.translation_path),
        char_count=row.char_count,
        error_message=row.error_message,
        updated_at=row.updated_at,
        segments=segments,
    )


def _ensure_text(paper: Paper) -> ExtractedPaperText:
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
    if not extracted.content.strip():
        raise HTTPException(status_code=422, detail="未能从 PDF 中抽取到正文文本")
    return extracted


async def _get_or_create_translation(
    session: AsyncSession,
    paper_id: str,
    target_lang: str,
) -> PaperTranslation:
    result = await session.execute(
        select(PaperTranslation).where(
            PaperTranslation.paper_id == paper_id,
            PaperTranslation.target_lang == target_lang,
        )
    )
    row = result.scalar_one_or_none()
    if row is not None:
        return row
    row = PaperTranslation(
        paper_id=paper_id,
        target_lang=target_lang,
        status=PaperTranslationStatus.pending,
    )
    session.add(row)
    await session.flush()
    return row


@router.post("/selection", response_model=TranslateSelectionOut)
async def translate_selection(body: TranslateSelectionBody) -> TranslateSelectionOut:
    """翻译用户在阅读器中选中的文本。"""
    source_text = strip_urls_emails(body.text).strip()
    if not source_text:
        raise HTTPException(status_code=400, detail="选中文本为空")
    try:
        translated = await translate_text(
            source_text,
            mode=body.mode,
            source_lang=body.source_lang,
            target_lang=body.target_lang,
        )
    except ProviderError as e:
        msg = str(e)
        # 目标语言/源语言不被翻译服务支持是用户输入问题，应该 400
        if any(
            t in msg
            for t in ("not valid", "is invalid", "target language", "source language")
        ):
            raise HTTPException(status_code=400, detail=msg) from e
        raise HTTPException(status_code=502, detail=msg) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"翻译失败：{e}") from e
    return TranslateSelectionOut(
        source_text=source_text,
        translated_text=translated,
        source_lang=body.source_lang,
        target_lang=body.target_lang,
        mode=body.mode,
    )


async def perform_full_translation(
    paper_id: str,
    *,
    source_lang: str = "auto",
    target_lang: str = "zh",
    mode: str = "free",
    force: bool = False,
) -> None:
    """全文翻译核心逻辑（worker / 后台调用）。

    自管 session；分块翻译（单块重试 + 断点续翻 + 段落映射），把状态/结果写回
    paper_translations 行。失败时只标 failed + 记错误，**不抛**（由调用方记日志）。
    """
    async with AsyncSessionLocal() as session:
        paper = await session.get(Paper, paper_id)
        if paper is None:
            logger.warning("[translate.worker] 文献不存在：%s", paper_id)
            return
        row = await _get_or_create_translation(session, paper_id, target_lang)
        try:
            extracted = _ensure_text(paper)
        except HTTPException as e:
            row.status = PaperTranslationStatus.failed
            row.error_message = str(e.detail)
            row.updated_at = datetime.now(UTC)
            await session.commit()
            return

        row.source_lang = source_lang
        row.target_lang = target_lang
        row.mode = PaperTranslationMode(mode)
        row.status = PaperTranslationStatus.running
        row.body_text_path = str(paper_body_path(paper.id).resolve())
        row.error_message = None
        row.updated_at = datetime.now(UTC)
        await session.commit()

        segments = build_translation_segments(extracted)
        chunks = [str(s["source"]) for s in segments]
        total = len(chunks)
        source_hash = _body_hash(extracted.content)

        if force:
            _clear_partial(paper.id, target_lang)
            done_parts: list[str] = []
        else:
            done_parts = _load_partial(
                paper.id, target_lang, source_hash=source_hash, mode=mode
            )
            if len(done_parts) > total:
                done_parts = []
        start_index = len(done_parts)
        if start_index:
            logger.info(
                "[translate] paper=%s 续翻：已完成 %s/%s 段，从第 %s 段继续",
                paper.id,
                start_index,
                total,
                start_index + 1,
            )

        try:
            for idx in range(start_index, total):
                part = await _translate_chunk_with_retry(
                    chunks[idx],
                    mode=mode,
                    source_lang=source_lang,
                    target_lang=target_lang,
                )
                done_parts.append(part)
                _save_partial(
                    paper.id,
                    target_lang,
                    source_hash=source_hash,
                    mode=mode,
                    chunks=done_parts,
                    total=total,
                )

            translated = "\n\n".join(done_parts).strip()
            out_path = translation_path(paper.id, target_lang)
            out_path.write_text(translated, encoding="utf-8")
            seg_out = [
                {
                    "index": s["index"],
                    "page": s["page"],
                    "source": s["source"],
                    "translated": done_parts[i],
                }
                for i, s in enumerate(segments)
            ]
            write_translation_segments(paper.id, target_lang, seg_out)
            row.translation_path = str(out_path.resolve())
            row.char_count = len(translated)
            row.status = PaperTranslationStatus.done
            row.error_message = None
            row.updated_at = datetime.now(UTC)
            await session.commit()
            _clear_partial(paper.id, target_lang)
            logger.info(
                "[translate] paper=%s 全文翻译完成（%s 段，%s 字）",
                paper.id,
                total,
                len(translated),
            )
        except Exception as e:  # ProviderError 或其它：标失败，进度已逐段落盘可续翻
            progress = f"（已完成 {len(done_parts)}/{total} 段，重试将从断点续翻）"
            row.status = PaperTranslationStatus.failed
            row.error_message = f"{e} {progress}"
            row.updated_at = datetime.now(UTC)
            await session.commit()
            logger.warning("[translate] paper=%s 全文翻译失败：%s", paper.id, e)


@router.post("/full", response_model=PaperTranslationOut)
async def translate_full_text(
    body: TranslateFullBody,
    session: AsyncSession = Depends(get_db),
) -> PaperTranslationOut:
    """入队全文翻译任务，立即返回 running 状态；worker 跑完写库，前端轮询 GET 取结果。"""
    paper = await session.get(Paper, body.paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")

    row = await _get_or_create_translation(session, paper.id, body.target_lang)
    existing = _read_translation(row.translation_path)
    if existing and row.status == PaperTranslationStatus.done and not body.force:
        return _translation_out(row)

    # 标记 running 并清错误，立即提交，让前端轮询能看到“处理中”
    row.source_lang = body.source_lang
    row.target_lang = body.target_lang
    row.mode = PaperTranslationMode(body.mode)
    row.status = PaperTranslationStatus.running
    row.error_message = None
    row.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(row)

    # 入队到 arq worker；队列不可用时降级为后台任务，保证功能不挂
    from app.queue import enqueue_full_translation

    await enqueue_full_translation(
        paper.id,
        source_lang=body.source_lang,
        target_lang=body.target_lang,
        mode=body.mode,
        force=body.force,
    )
    return _translation_out(row)
