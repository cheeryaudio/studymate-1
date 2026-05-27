from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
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
from app.utils.pdf_text import (
    ExtractedPaperText,
    extract_pdf_text,
    paper_body_path,
    read_body_cache,
    strip_urls_emails,
    translation_chunks,
    translation_path,
    write_body_cache,
)

router = APIRouter()


def _read_translation(path: str | None) -> str | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    return p.read_text(encoding="utf-8")


def _translation_out(row: PaperTranslation) -> PaperTranslationOut:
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
        if any(t in msg for t in ("not valid", "is invalid", "target language", "source language")):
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


@router.post("/full", response_model=PaperTranslationOut)
async def translate_full_text(
    body: TranslateFullBody,
    session: AsyncSession = Depends(get_db),
) -> PaperTranslationOut:
    """翻译单篇文献参考文献前正文，并与文献绑定保存。"""
    paper = await session.get(Paper, body.paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="文献不存在")

    row = await _get_or_create_translation(session, paper.id, body.target_lang)
    existing = _read_translation(row.translation_path)
    if existing and row.status == PaperTranslationStatus.done and not body.force:
        return _translation_out(row)

    extracted = _ensure_text(paper)
    row.source_lang = body.source_lang
    row.target_lang = body.target_lang
    row.mode = PaperTranslationMode(body.mode)
    row.status = PaperTranslationStatus.running
    row.body_text_path = str(paper_body_path(paper.id).resolve())
    row.error_message = None
    row.updated_at = datetime.now(timezone.utc)
    await session.commit()

    try:
        translated_parts: list[str] = []
        for chunk in translation_chunks(extracted.content):
            translated_parts.append(
                await translate_text(
                    chunk,
                    mode=body.mode,
                    source_lang=body.source_lang,
                    target_lang=body.target_lang,
                )
            )
        translated = "\n\n".join(translated_parts).strip()
        out_path = translation_path(paper.id, body.target_lang)
        out_path.write_text(translated, encoding="utf-8")
        row.translation_path = str(out_path.resolve())
        row.char_count = len(translated)
        row.status = PaperTranslationStatus.done
        row.error_message = None
        row.updated_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(row)
        return _translation_out(row)
    except ProviderError as e:
        row.status = PaperTranslationStatus.failed
        row.error_message = str(e)
        row.updated_at = datetime.now(timezone.utc)
        await session.commit()
        raise HTTPException(status_code=502, detail=str(e)) from e
    except Exception as e:
        row.status = PaperTranslationStatus.failed
        row.error_message = str(e)
        row.updated_at = datetime.now(timezone.utc)
        await session.commit()
        raise HTTPException(status_code=500, detail=f"全文翻译失败：{e}") from e

