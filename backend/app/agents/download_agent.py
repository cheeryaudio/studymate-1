# DownloadAgent：arXiv 直链 → PubMed/PMC → Unpaywall(DOI) → 原始 URL，校验 PDF 魔数。
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask
from app.rag.paper_identity import find_existing_paper
from app.utils.file_manager import get_paper_path

_EUTILS_ELINK = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi"
_UNPAYWALL = "https://api.unpaywall.org/v2"
_UA = "ScholarMind/1.0 (academic research tool)"


def _quote_doi(doi: str) -> str:
    """Unpaywall 路径中的 DOI 需 URL 编码（含 /、括号等）。"""
    return quote(doi, safe="")


def _pmid_from_pubmed_url(pubmed_url: str) -> str | None:
    if not pubmed_url:
        return None
    s = str(pubmed_url).strip()
    m = re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", s, re.I)
    if m:
        return m.group(1)
    m2 = re.search(r"/(\d+)/?(?:\?|$)", s)
    if m2:
        return m2.group(1)
    return None


def _parse_pmc_id_from_elink(data: dict[str, Any], pmid: str) -> str | None:
    result = data.get("result") or {}
    node = result.get(pmid)
    if not isinstance(node, dict):
        return None
    for ls in node.get("linksets") or []:
        if not isinstance(ls, dict):
            continue
        if str(ls.get("dbto", "")).lower() == "pmc":
            links = ls.get("links") or []
            if links:
                return str(links[0]).strip()
        for ldb in ls.get("linksetdbs") or []:
            if not isinstance(ldb, dict):
                continue
            if str(ldb.get("dbto", "")).lower() == "pmc":
                links = ldb.get("links") or []
                if links:
                    return str(links[0]).strip()
    return None


def _pmc_article_pdf_url(pmc_link: str) -> str:
    p = str(pmc_link).strip().upper()
    if p.startswith("PMC"):
        part = p
    else:
        part = f"PMC{pmc_link.strip()}"
    return f"https://www.ncbi.nlm.nih.gov/pmc/articles/{part}/pdf/"


class DownloadAgent(BaseAgent):
    name = "download"

    async def _update_progress(
        self,
        task_id: str | None,
        *,
        downloaded_bytes: int,
        total_bytes: int | None,
        phase: str = "downloading",
        force: bool = False,
    ) -> None:
        if not task_id:
            return
        task = await self.db.get(AgentTask, task_id)
        if task is None:
            return
        percent = None
        if total_bytes and total_bytes > 0:
            percent = min(100.0, downloaded_bytes * 100.0 / total_bytes)
        previous = (task.output_data or {}).get("download") if isinstance(task.output_data, dict) else None
        if not force and isinstance(previous, dict):
            prev_bytes = int(previous.get("downloaded_bytes") or 0)
            if downloaded_bytes - prev_bytes < 256 * 1024:
                return
        task.output_data = {
            **(task.output_data or {}),
            "download": {
                "phase": phase,
                "downloaded_bytes": downloaded_bytes,
                "total_bytes": total_bytes,
                "percent": percent,
            },
        }
        await self.db.commit()

    async def _get_pmc_pdf_url(self, _doi: str | None, pubmed_url: str | None) -> str | None:
        """PubMed → NCBI elink(pmc) → PMC 文章 PDF 目录 URL；失败返回 None。"""
        pmid = _pmid_from_pubmed_url(pubmed_url or "")
        if not pmid:
            return None
        params = {
            "dbfrom": "pubmed",
            "db": "pmc",
            "id": pmid,
            "retmode": "json",
        }
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers={"User-Agent": _UA},
            ) as client:
                r = await client.get(_EUTILS_ELINK, params=params)
                if r.status_code != 200:
                    self.log(f"PMC elink HTTP {r.status_code} pmid={pmid}")
                    return None
                data = r.json()
        except Exception as e:
            self.log(f"PMC elink 失败 pmid={pmid}: {e}")
            return None

        pmc_raw = _parse_pmc_id_from_elink(data, pmid)
        if not pmc_raw:
            return None

        pdf_url = _pmc_article_pdf_url(pmc_raw)
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers={"User-Agent": _UA},
            ) as client:
                h = await client.head(pdf_url)
                if 200 <= h.status_code < 300:
                    return pdf_url
                if h.status_code in (405, 403, 501):
                    g = await client.get(
                        pdf_url,
                        headers={"Range": "bytes=0-4095"},
                    )
                    if g.status_code in (200, 206) and len(g.content) >= 4 and g.content[:4] == b"%PDF":
                        return pdf_url
                self.log(f"PMC PDF 不可访问 status={h.status_code} url={pdf_url}")
        except Exception as e:
            self.log(f"PMC PDF 校验失败 {pdf_url}: {e}")
        return None

    async def _get_unpaywall_url(self, doi: str | None) -> str | None:
        if not doi:
            return None
        d = str(doi).strip()
        if not d:
            return None
        d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d, flags=re.I).strip()
        url = f"{_UNPAYWALL}/{_quote_doi(d)}"
        params = {"email": "scholarmind@research.tool"}
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers={"User-Agent": _UA},
            ) as client:
                r = await client.get(url, params=params)
                if r.status_code != 200:
                    self.log(f"Unpaywall HTTP {r.status_code} doi={d}")
                    return None
                data = r.json()
        except Exception as e:
            self.log(f"Unpaywall 失败 doi={d}: {e}")
            return None

        loc = data.get("best_oa_location")
        if not isinstance(loc, dict):
            return None
        pdf_u = loc.get("url_for_pdf") or loc.get("url")
        if pdf_u and isinstance(pdf_u, str) and pdf_u.strip():
            return pdf_u.strip()
        return None

    async def _download_pdf(self, paper_id: str, pdf_url: str, task_id: str | None = None) -> Path:
        save_path = get_paper_path(paper_id) / "paper.pdf"
        save_path.parent.mkdir(parents=True, exist_ok=True)

        async with httpx.AsyncClient(
            timeout=60.0,
            follow_redirects=True,
            headers={"User-Agent": _UA},
        ) as client:
            async with client.stream("GET", pdf_url) as r:
                r.raise_for_status()
                total_bytes = int(r.headers.get("content-length") or 0) or None
                downloaded = 0
                first = bytearray()
                last_update = 0.0
                await self._update_progress(
                    task_id,
                    downloaded_bytes=0,
                    total_bytes=total_bytes,
                    force=True,
                )
                with save_path.open("wb") as f:
                    async for chunk in r.aiter_bytes(64 * 1024):
                        if not chunk:
                            continue
                        if len(first) < 4:
                            first.extend(chunk[: 4 - len(first)])
                        f.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_update >= 0.5:
                            await self._update_progress(
                                task_id,
                                downloaded_bytes=downloaded,
                                total_bytes=total_bytes,
                            )
                            last_update = now

        if len(first) < 4 or bytes(first[:4]) != b"%PDF":
            save_path.unlink(missing_ok=True)
            raise RuntimeError(f"下载内容不是有效 PDF（前4字节：{bytes(first[:4])!r}）")

        size = save_path.stat().st_size
        await self._update_progress(
            task_id,
            downloaded_bytes=size,
            total_bytes=total_bytes or size,
            phase="completed",
            force=True,
        )
        self.log(f"PDF 下载成功，大小 {size / 1024:.1f} KB")
        return save_path

    async def run(self, input: dict) -> dict:
        paper_id = str(input["paper_id"])
        task_id = str(input.get("_task_id") or "") or None
        arxiv_id = input.get("arxiv_id")
        url = input.get("url") or ""
        doi = input.get("doi")
        source_raw = str(input.get("source") or "").strip().lower()

        result = await self.db.execute(select(Paper).where(Paper.id == paper_id))
        paper = result.scalar_one_or_none()
        if paper is None:
            raise ValueError(f"Paper 不存在: {paper_id}")

        existing = await find_existing_paper(
            self.db,
            {"doi": paper.doi, "arxiv_id": paper.arxiv_id, "title": paper.title},
            exclude_paper_id=paper.id,
        )
        if existing is not None:
            paper.status = PaperStatus.rejected
            await self.db.commit()
            raise RuntimeError(
                f"库内已存在该文献，不重复下载：{existing.title or existing.id} (paper_id={existing.id})"
            )

        if not source_raw and paper.source:
            source_raw = str(paper.source.value).lower()

        paper.status = PaperStatus.downloading
        await self.db.commit()

        pdf_url: str | None = None
        method_used: str | None = None

        # 1) arXiv 直链
        if arxiv_id:
            aid = str(arxiv_id).strip().replace("arXiv:", "").strip()
            if aid.lower().endswith(".pdf"):
                aid = aid[:-4]
            if aid:
                pdf_url = f"https://arxiv.org/pdf/{aid}.pdf"
                method_used = "arxiv"

        # 2) PubMed → PMC 开放全文
        if not pdf_url and source_raw == "pubmed":
            pmc_url = await self._get_pmc_pdf_url(doi, str(url) if url else None)
            if pmc_url:
                pdf_url = pmc_url
                method_used = "pmc"

        # 3) DOI → Unpaywall
        if not pdf_url and doi:
            oa_url = await self._get_unpaywall_url(doi)
            if oa_url:
                pdf_url = oa_url
                method_used = "unpaywall"

        # 4) 原始 URL（最后手段）
        if not pdf_url and url:
            pdf_url = str(url).strip()
            method_used = "direct_url"

        if not pdf_url:
            paper.status = PaperStatus.rejected
            await self.db.commit()
            raise RuntimeError("无法找到任何可用的 PDF 链接（已尝试 arXiv / PMC / Unpaywall / URL）")

        self.log(f"尝试下载 [{method_used}] {pdf_url}")
        try:
            path = await self._download_pdf(paper_id, pdf_url, task_id)
        except Exception as e:
            paper.status = PaperStatus.rejected
            await self.db.commit()
            raise RuntimeError(f"PDF 下载失败 [{method_used}]: {e}") from e

        paper.local_path = str(path.resolve())
        paper.status = PaperStatus.downloaded
        await self.db.commit()

        return {
            "paper_id": paper_id,
            "path": paper.local_path,
            "method": method_used,
            "size_bytes": path.stat().st_size,
            "download": {
                "phase": "completed",
                "downloaded_bytes": path.stat().st_size,
                "total_bytes": path.stat().st_size,
                "percent": 100.0,
            },
        }
