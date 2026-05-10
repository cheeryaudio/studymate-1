# PreprocessAgent：PDF 文本清洗、分块并写入 to_vectorize/chunks.json。
from __future__ import annotations

import json
import re
from pathlib import Path

from pypdf import PdfReader
from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.paper import Paper, PaperStatus
from app.utils.file_manager import get_to_vectorize_path


def _strip_urls_emails(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\S+@\S+\.\S+", "", text)
    return text


def _clean_page_text(raw: str) -> str:
    lines = raw.splitlines()
    while lines and len(lines[0].strip()) <= 5:
        lines.pop(0)
    while lines and len(lines[-1].strip()) <= 5:
        lines.pop()
    body = "\n".join(lines)
    body = _strip_urls_emails(body)
    return re.sub(r"\s+", " ", body).strip()


def _sentence_chunks(text: str, chunk_size: int = 512, overlap: int = 64) -> list[str]:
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


class PreprocessAgent(BaseAgent):
    name = "preprocess"

    async def run(self, input: dict) -> dict:
        paper_id = str(input["paper_id"])
        r = await self.db.execute(select(Paper).where(Paper.id == paper_id))
        paper = r.scalar_one_or_none()
        if paper is None:
            raise ValueError(f"Paper 不存在: {paper_id}")
        if not paper.local_path:
            raise RuntimeError("缺少 local_path，无法预处理")

        pdf_path = Path(paper.local_path)
        if not pdf_path.is_file():
            raise FileNotFoundError(str(pdf_path))

        reader = PdfReader(str(pdf_path))
        all_chunks: list[dict] = []
        cid = 0
        for page_idx, page in enumerate(reader.pages):
            raw = page.extract_text() or ""
            cleaned = _clean_page_text(raw)
            if not cleaned:
                continue
            for piece in _sentence_chunks(cleaned):
                all_chunks.append(
                    {
                        "id": cid,
                        "text": piece,
                        "page": page_idx + 1,
                        "char_start": 0,
                    }
                )
                cid += 1

        out_dir = get_to_vectorize_path(paper_id)
        out_file = out_dir / "chunks.json"
        payload = {"paper_id": paper_id, "chunks": all_chunks}
        out_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        paper.status = PaperStatus.pending_vectorize
        await self.db.commit()

        return {"paper_id": paper_id, "chunks": len(all_chunks)}
