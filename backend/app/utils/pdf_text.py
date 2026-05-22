from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pypdf import PdfReader

from app.utils.file_manager import get_paper_path


REF_HEADING_RE = re.compile(
    r"(?im)^\s*(references|bibliography|reference\s+list|参考文献|参考资料)\s*$"
)
URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")


@dataclass(frozen=True)
class PageText:
    page: int
    text: str


@dataclass(frozen=True)
class ExtractedPaperText:
    content: str
    pages: list[PageText]
    char_count: int
    has_references_truncated: bool


def strip_urls_emails(text: str) -> str:
    text = URL_RE.sub("", text)
    text = EMAIL_RE.sub("", text)
    return text


def clean_page_text(raw: str) -> str:
    lines = raw.splitlines()
    while lines and len(lines[0].strip()) <= 5:
        lines.pop(0)
    while lines and len(lines[-1].strip()) <= 5:
        lines.pop()
    body = "\n".join(lines)
    body = strip_urls_emails(body)
    return re.sub(r"\s+", " ", body).strip()


def sentence_chunks(text: str, chunk_size: int = 512, overlap: int = 64) -> list[str]:
    if not text.strip():
        return []
    parts = re.split(r"(?<=[。！？.!?])\s+", text)
    sents = [p.strip() for p in parts if p and p.strip()]
    if not sents:
        return [text[:chunk_size]]
    out: list[str] = []
    cur = ""
    for s in sents:
        if not cur:
            cur = s
        elif len(cur) + 1 + len(s) <= chunk_size:
            cur = f"{cur} {s}"
        else:
            out.append(cur)
            tail = cur[-overlap:] if len(cur) > overlap else cur
            cur = f"{tail} {s}".strip()
    if cur:
        out.append(cur)
    return out


def translation_chunks(text: str, chunk_size: int = 1800) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for paragraph in paragraphs or [text.strip()]:
        if not cur:
            cur = paragraph
        elif len(cur) + len(paragraph) + 2 <= chunk_size:
            cur = f"{cur}\n\n{paragraph}"
        else:
            chunks.extend(sentence_chunks(cur, chunk_size=chunk_size, overlap=0))
            cur = paragraph
    if cur:
        chunks.extend(sentence_chunks(cur, chunk_size=chunk_size, overlap=0))
    return [c for c in chunks if c.strip()]


def _truncate_pages_before_references(pages: list[PageText]) -> tuple[list[PageText], bool]:
    if not pages:
        return [], False

    joined_parts: list[str] = []
    spans: list[tuple[int, int, PageText]] = []
    cursor = 0
    for idx, page in enumerate(pages):
        if idx:
            joined_parts.append("\n\n")
            cursor += 2
        start = cursor
        joined_parts.append(page.text)
        cursor += len(page.text)
        spans.append((start, cursor, page))

    full = "".join(joined_parts)
    match = REF_HEADING_RE.search(full)
    if not match:
        return pages, False

    cutoff = match.start()
    truncated: list[PageText] = []
    for start, end, page in spans:
        if start >= cutoff:
            break
        if end <= cutoff:
            text = page.text
        else:
            text = page.text[: max(0, cutoff - start)].strip()
        if text:
            truncated.append(PageText(page=page.page, text=text))
    return truncated, True


def extract_pdf_text(pdf_path: Path) -> ExtractedPaperText:
    reader = PdfReader(str(pdf_path))
    pages: list[PageText] = []
    for page_idx, page in enumerate(reader.pages):
        cleaned = clean_page_text(page.extract_text() or "")
        if cleaned:
            pages.append(PageText(page=page_idx + 1, text=cleaned))

    pages, truncated = _truncate_pages_before_references(pages)
    content = "\n\n".join(page.text for page in pages).strip()
    return ExtractedPaperText(
        content=content,
        pages=pages,
        char_count=len(content),
        has_references_truncated=truncated,
    )


def paper_body_path(paper_id: str) -> Path:
    return get_paper_path(paper_id) / "body.txt"


def paper_body_meta_path(paper_id: str) -> Path:
    return get_paper_path(paper_id) / "body.meta.json"


def translation_path(paper_id: str, target_lang: str = "zh") -> Path:
    safe_lang = re.sub(r"[^A-Za-z0-9_-]+", "_", target_lang or "zh")
    return get_paper_path(paper_id) / f"translation.{safe_lang}.txt"


def write_body_cache(paper_id: str, extracted: ExtractedPaperText) -> None:
    paper_body_path(paper_id).write_text(extracted.content, encoding="utf-8")
    meta = {
        "paper_id": paper_id,
        "char_count": extracted.char_count,
        "has_references_truncated": extracted.has_references_truncated,
        "pages": [{"page": p.page, "char_count": len(p.text)} for p in extracted.pages],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    paper_body_meta_path(paper_id).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def read_body_cache(paper_id: str) -> ExtractedPaperText | None:
    body_path = paper_body_path(paper_id)
    if not body_path.is_file():
        return None
    content = body_path.read_text(encoding="utf-8")
    truncated = False
    meta_path = paper_body_meta_path(paper_id)
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            truncated = bool(meta.get("has_references_truncated"))
        except Exception:
            truncated = False
    return ExtractedPaperText(
        content=content,
        pages=[PageText(page=1, text=content)] if content else [],
        char_count=len(content),
        has_references_truncated=truncated,
    )

