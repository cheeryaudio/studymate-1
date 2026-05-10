# DownloadAgent：按 arXiv / 原始 URL / Sci-Hub 顺序尝试下载 PDF 并校验魔数。
from __future__ import annotations

import httpx
from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.paper import Paper, PaperStatus
from app.utils.file_manager import get_paper_path


class DownloadAgent(BaseAgent):
    name = "download"

    async def run(self, input: dict) -> dict:
        paper_id = str(input["paper_id"])
        arxiv_id = input.get("arxiv_id")
        url = input.get("url")
        doi = input.get("doi")

        result = await self.db.execute(select(Paper).where(Paper.id == paper_id))
        paper = result.scalar_one_or_none()
        if paper is None:
            raise ValueError(f"Paper 不存在: {paper_id}")

        paper.status = PaperStatus.downloading
        await self.db.commit()

        dest_dir = get_paper_path(paper_id)
        dest_file = dest_dir / "paper.pdf"
        pdf_bytes: bytes | None = None

        urls_try: list[str] = []
        if arxiv_id:
            aid = str(arxiv_id).strip().replace("arXiv:", "")
            urls_try.append(f"https://arxiv.org/pdf/{aid}.pdf")
        if url and str(url).lower().endswith(".pdf"):
            urls_try.append(str(url))
        elif url:
            urls_try.append(str(url))
        if doi:
            urls_try.append(f"https://sci-hub.se/{doi}")

        async with httpx.AsyncClient(
            timeout=60.0,
            follow_redirects=True,
            headers={"User-Agent": "ScholarMind/0.1 (research bot)"},
        ) as client:
            for u in urls_try:
                if not u:
                    continue
                try:
                    self.log(f"尝试下载 {u}")
                    r = await client.get(u)
                    if r.status_code != 200:
                        continue
                    b = r.content
                    if len(b) >= 4 and b[:4] == b"%PDF":
                        pdf_bytes = b
                        break
                except Exception as e:
                    self.log(f"下载失败 {u}: {e}")

        if pdf_bytes is None:
            paper.status = PaperStatus.rejected
            await self.db.commit()
            raise RuntimeError("无法下载有效 PDF（已尝试 arXiv / URL / Sci-Hub）")

        dest_file.write_bytes(pdf_bytes)
        paper.local_path = str(dest_file.resolve())
        paper.status = PaperStatus.downloaded
        await self.db.commit()

        return {
            "paper_id": paper_id,
            "path": paper.local_path,
            "size_bytes": len(pdf_bytes),
        }
