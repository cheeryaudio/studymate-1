# PreprocessAgent：PDF 文本清洗、分块并写入 to_vectorize/chunks.json。
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.paper import Paper, PaperStatus
from app.utils.file_manager import get_to_vectorize_path
from app.utils.pdf_text import extract_pdf_text, sentence_chunks, write_body_cache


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

        extracted = extract_pdf_text(pdf_path)
        write_body_cache(paper_id, extracted)
        all_chunks: list[dict] = []
        cid = 0
        for page in extracted.pages:
            for piece in sentence_chunks(page.text):
                all_chunks.append(
                    {
                        "id": cid,
                        "text": piece,
                        "page": page.page,
                        "char_start": 0,
                    }
                )
                cid += 1

        out_dir = get_to_vectorize_path(paper_id)
        out_file = out_dir / "chunks.json"
        payload = {"paper_id": paper_id, "chunks": all_chunks}
        out_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        paper.status = PaperStatus.pending_vectorize
        paper.updated_at = datetime.now(timezone.utc)
        await self.db.commit()

        return {"paper_id": paper_id, "chunks": len(all_chunks)}
