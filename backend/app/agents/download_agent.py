# DownloadAgent：arXiv 直链 → PubMed/PMC → Unpaywall(DOI) → 原始 URL，校验 PDF 魔数。
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask
from app.rag.paper_identity import find_existing_paper
from app.utils.file_manager import get_paper_path

_EUTILS_ELINK = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi"
_UNPAYWALL = "https://api.unpaywall.org/v2"

# 学术工具自报家门（用于 API 调用如 Unpaywall / NCBI elink，这些 API 鼓励披露身份）
_API_UA = "StudyMate/1.0 (academic research tool; mailto:studymate@research.tool)"

# PDF 下载用浏览器 UA —— 出版方 CDN（MDPI / ASM / Elsevier 旗下…）会基于 UA 拦截非浏览器请求
_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _browser_headers(referer: str | None = None) -> dict[str, str]:
    """模拟浏览器请求 PDF 时常用的头部，给出版方 CDN 看的。"""
    h = {
        "User-Agent": _BROWSER_UA,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "application/pdf;q=0.95,image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    }
    if referer:
        h["Referer"] = referer
        h["Sec-Fetch-Site"] = "same-origin"
    return h


def _origin(url: str) -> str | None:
    try:
        p = urlparse(url)
        if p.scheme and p.netloc:
            return f"{p.scheme}://{p.netloc}/"
    except Exception:
        return None
    return None


class _BotChallengeError(RuntimeError):
    """publisher 返回 HTML 而非 PDF —— 通常是 Akamai/CF 的 JS 挑战。
    上层据此触发 Playwright 兜底。"""


# 已知部署 Akamai / Cloudflare 强 bot 防护、headless 也常常拿不到 PDF 的出版方
# 这些站即使 Unpaywall 标 `open`，自动下载也可能失败 —— 给 agent 一个高风险信号
_BOT_PROTECTED_DOMAINS = {
    "mdpi.com",
    "www.mdpi.com",
    "sciencedirect.com",
    "www.sciencedirect.com",
    "linkinghub.elsevier.com",
    "journalofdairyscience.org",
    "www.journalofdairyscience.org",
    "onlinelibrary.wiley.com",
    "wiley.com",
    "asm.org",
    "aem.asm.org",
    "jb.asm.org",
    "mbio.asm.org",
    "journals.asm.org",
    "tandfonline.com",
    "www.tandfonline.com",
    "academic.oup.com",
    "iopscience.iop.org",
    "pubs.acs.org",
    "pubs.rsc.org",
    "journals.aps.org",
    "ieee.org",
    "ieeexplore.ieee.org",
}

# 已知友好（仓库/政府站/arXiv 系）—— 这些 Unpaywall 标 open 时几乎都能下到
_FRIENDLY_DOMAINS = {
    "arxiv.org",
    "biorxiv.org",
    "www.biorxiv.org",
    "medrxiv.org",
    "www.medrxiv.org",
    "europepmc.org",
    "www.ebi.ac.uk",
    "plos.org",
    "journals.plos.org",
    "f1000research.com",
    "elifesciences.org",
    "frontiersin.org",
    "www.frontiersin.org",
    "ncbi.nlm.nih.gov",
    "pmc.ncbi.nlm.nih.gov",
    "www.ncbi.nlm.nih.gov",
    "semanticscholar.org",
    "researchgate.net",  # 通常能拿，偶尔限制
}


def assess_download_risk(
    *,
    oa_status: str,
    arxiv_id: str | None,
    oa_url: str | None,
    paper_url: str | None,
    host_type: str | None = None,
) -> str:
    """根据 OA 状态 + 域名启发式判定下载难度：
    - "low":   arXiv / 仓库 / 友好 OA 站 → 几乎一定能下
    - "high":  已知 bot 防护出版方 → 大概率失败，建议找 arXiv preprint 替代
    - "medium": OA 但来源未知，或非闭源但 host 不明 → 可以试，可能失败
    - "blocked": 明确 closed → 没法直接下载
    """
    if arxiv_id and str(arxiv_id).strip():
        return "low"
    if oa_status == "closed":
        return "blocked"

    def _host(u: str | None) -> str | None:
        if not u:
            return None
        try:
            h = urlparse(u).netloc.lower()
            return h
        except Exception:
            return None

    hosts = {_host(oa_url), _host(paper_url)}
    hosts.discard(None)
    if any(h in _FRIENDLY_DOMAINS for h in hosts):
        return "low"
    if any(h in _BOT_PROTECTED_DOMAINS for h in hosts):
        return "high"
    if oa_status == "open":
        # OA 但 host 未知 —— 通常能下
        return "medium" if host_type == "publisher" else "low"
    # oa_status == "unknown"
    return "medium"


async def check_oa_status(
    doi: str | None,
    arxiv_id: str | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """轻量预查论文 OA 状态。返回：
    {
      "oa_status": "open" | "closed" | "unknown",
      "oa_url":   "...pdf 直链..." | None,
      "host_type": "publisher" | "repository" | None,
      "license":  "cc-by" | "..." | None,
    }
    用法：search 阶段批量并发跑，用结果给 agent 标注哪些值得排队。
    arXiv 总判 open（arXiv 全是 OA 预印）。
    """
    if arxiv_id and str(arxiv_id).strip():
        return {"oa_status": "open", "oa_url": None, "host_type": "repository", "license": None}

    if not doi or not str(doi).strip():
        return {"oa_status": "unknown", "oa_url": None, "host_type": None, "license": None}

    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(doi).strip(), flags=re.I).strip()
    if not d:
        return {"oa_status": "unknown", "oa_url": None, "host_type": None, "license": None}

    url = f"{_UNPAYWALL}/{_quote_doi(d)}"
    params = {"email": "studymate@research.tool"}
    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers={"User-Agent": _API_UA}
        ) as client:
            r = await client.get(url, params=params)
            if r.status_code == 404:
                # Unpaywall 没收录 → 未知状态而非闭源
                return {"oa_status": "unknown", "oa_url": None, "host_type": None, "license": None}
            if r.status_code != 200:
                return {"oa_status": "unknown", "oa_url": None, "host_type": None, "license": None}
            data = r.json()
    except Exception:
        return {"oa_status": "unknown", "oa_url": None, "host_type": None, "license": None}

    is_oa = bool(data.get("is_oa"))
    loc = data.get("best_oa_location") if is_oa else None
    oa_url = None
    host_type = None
    license_ = None
    if isinstance(loc, dict):
        u = loc.get("url_for_pdf") or loc.get("url")
        if isinstance(u, str) and u.strip():
            oa_url = u.strip()
        host_type = loc.get("host_type") or None
        license_ = loc.get("license") or None
    return {
        "oa_status": "open" if is_oa else "closed",
        "oa_url": oa_url,
        "host_type": host_type,
        "license": license_,
    }


def _looks_like_bot_challenge(err: Exception) -> bool:
    if isinstance(err, _BotChallengeError):
        return True
    msg = str(err)
    # httpx/curl_cffi 的 403 + Akamai 特征
    if "403" in msg and ("Forbidden" in msg or "Access Denied" in msg):
        return True
    if "下载内容不是有效 PDF" in msg and "<" in msg:
        return True
    return False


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
    """elink JSON 响应顶层是 {linksets:[{linksetdbs:[{linkname,dbto,links:[...]}]}]} —— 没有 result 包装。
    需要 linkname == 'pubmed_pmc' 才是"同篇 PMC 版本"。"""
    for ls in data.get("linksets") or []:
        if not isinstance(ls, dict):
            continue
        for ldb in ls.get("linksetdbs") or []:
            if not isinstance(ldb, dict):
                continue
            link_name = str(ldb.get("linkname") or "").lower()
            dbto = str(ldb.get("dbto") or "").lower()
            # 优先匹配指定的 linkname；退而求其次只看 dbto=pmc
            if link_name == "pubmed_pmc" and dbto == "pmc":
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
        """PubMed → NCBI elink(pmc, linkname=pubmed_pmc) → PMC 文章 PDF；失败返回 None。
        ⚠ 一定要带 linkname=pubmed_pmc，否则返回的是"引用本文的 PMC 论文列表"，方向反了。
        """
        pmid = _pmid_from_pubmed_url(pubmed_url or "")
        if not pmid:
            return None
        params = {
            "dbfrom": "pubmed",
            "db": "pmc",
            "linkname": "pubmed_pmc",
            "id": pmid,
            "retmode": "json",
        }
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers={"User-Agent": _API_UA},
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
        # PMC PDF 探测：用浏览器 UA（NCBI 自己的 CDN 对浏览器请求最宽容）
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers=_browser_headers(referer=_origin(pdf_url)),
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
        params = {"email": "studymate@research.tool"}
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers={"User-Agent": _API_UA},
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

    async def _download_pdf(
        self,
        paper_id: str,
        pdf_url: str,
        task_id: str | None = None,
        referer: str | None = None,
    ) -> Path:
        save_path = get_paper_path(paper_id) / "paper.pdf"
        save_path.parent.mkdir(parents=True, exist_ok=True)

        # 出版方 CDN（MDPI / Elsevier / ASM / Wiley…）多家使用 Akamai Bot Manager，
        # 仅靠 UA + headers 改不过 TLS 指纹检测，会直接 403 或扔 HTML 落地页。
        # 用 curl_cffi 模仿 Chrome 的 TLS handshake 才能拿到真正的 PDF。
        from curl_cffi.requests import AsyncSession  # 局部 import，避免影响其它路径

        headers = _browser_headers(referer=referer or _origin(pdf_url))

        async with AsyncSession(impersonate="chrome", timeout=60.0) as session:
            r = await session.get(pdf_url, headers=headers, allow_redirects=True, stream=True)
            if r.status_code < 200 or r.status_code >= 300:
                # 关闭流并报错（curl_cffi 不会自动 raise_for_status）
                try:
                    await r.aclose()
                except Exception:
                    pass
                raise RuntimeError(f"HTTP {r.status_code}")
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
                async for chunk in r.aiter_content(chunk_size=64 * 1024):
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
            await r.aclose()

        if len(first) < 4 or bytes(first[:4]) != b"%PDF":
            html_head = bytes(first[:4])
            save_path.unlink(missing_ok=True)
            # 探测 Akamai/Cloudflare bot interstitial 特征，给上层更明确的判定
            looks_html = html_head[:1] == b"<" or html_head[:1] == b"\n"
            if looks_html:
                raise _BotChallengeError(
                    "出版方返回 HTML 落地页（疑似 Akamai/Cloudflare 反爬挑战）"
                )
            raise RuntimeError(f"下载内容不是有效 PDF（前4字节：{html_head!r}）")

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

    async def _playwright_download(
        self,
        paper_id: str,
        pdf_url: str,
        task_id: str | None = None,
        article_url: str | None = None,
    ) -> Path:
        """启动 headless Chromium 走完整浏览器栈拿 PDF —— 兜底方案。
        先 navigate 文章页通过 Akamai/CF 的 JS 挑战 & set cookies，
        再用 context.request.get() 复用同一 session 拉 PDF 字节。
        """
        from playwright.async_api import async_playwright

        save_path = get_paper_path(paper_id) / "paper.pdf"
        save_path.parent.mkdir(parents=True, exist_ok=True)

        await self._update_progress(
            task_id,
            downloaded_bytes=0,
            total_bytes=None,
            phase="playwright_launching",
            force=True,
        )

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                context = await browser.new_context(
                    user_agent=_BROWSER_UA,
                    accept_downloads=True,
                    viewport={"width": 1280, "height": 800},
                    locale="en-US",
                )
                page = await context.new_page()

                # 1) 先访问文章页（用 url 作为 article_url 时同样有效）
                #    这一步让 Akamai 把 bm_sv / bm_sz / ak_bmsc cookies set 给浏览器
                if article_url:
                    try:
                        await page.goto(article_url, wait_until="domcontentloaded", timeout=30000)
                        # 给 JS 挑战留点时间执行
                        try:
                            await page.wait_for_load_state("networkidle", timeout=8000)
                        except Exception:
                            pass
                    except Exception as e:
                        self.log(f"playwright 访问文章页失败（继续尝试 PDF）：{e}")

                # 2) 用 context.request 拉 PDF —— 自动带上刚拿到的 cookies
                self.log(f"playwright 请求 PDF: {pdf_url}")
                resp = await context.request.get(
                    pdf_url,
                    headers={
                        "Accept": "application/pdf,*/*;q=0.8",
                        "Referer": article_url or _origin(pdf_url) or "",
                    },
                    max_redirects=10,
                )
                status = resp.status
                if status < 200 or status >= 300:
                    raise RuntimeError(f"HTTP {status}")
                body = await resp.body()
                ct = (resp.headers.get("content-type") or "").lower()
                if not body or body[:4] != b"%PDF":
                    # 有时第一次还是 interstitial，再试一次（cookies 已激活）
                    self.log(f"playwright 第一次拿到非 PDF（ct={ct}, head={body[:8]!r}），重试...")
                    await page.wait_for_timeout(2500)
                    resp2 = await context.request.get(
                        pdf_url,
                        headers={
                            "Accept": "application/pdf,*/*;q=0.8",
                            "Referer": article_url or _origin(pdf_url) or "",
                        },
                        max_redirects=10,
                    )
                    if resp2.status < 200 or resp2.status >= 300:
                        raise RuntimeError(f"HTTP {resp2.status}")
                    body = await resp2.body()
                    if not body or body[:4] != b"%PDF":
                        raise RuntimeError(
                            f"playwright 重试仍非 PDF（前 4 字节：{body[:4]!r}）"
                        )

                save_path.write_bytes(body)
            finally:
                await browser.close()

        size = save_path.stat().st_size
        await self._update_progress(
            task_id,
            downloaded_bytes=size,
            total_bytes=size,
            phase="completed",
            force=True,
        )
        self.log(f"PDF 下载成功 [playwright]，大小 {size / 1024:.1f} KB")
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

        # 收集候选 PDF URL：arXiv → PMC → Unpaywall → 原始 URL，每项带 referer
        candidates: list[tuple[str, str, str | None]] = []

        if arxiv_id:
            aid = str(arxiv_id).strip().replace("arXiv:", "").strip()
            if aid.lower().endswith(".pdf"):
                aid = aid[:-4]
            if aid:
                candidates.append(
                    ("arxiv", f"https://arxiv.org/pdf/{aid}.pdf", f"https://arxiv.org/abs/{aid}")
                )

        if source_raw == "pubmed":
            pmc_url = await self._get_pmc_pdf_url(doi, str(url) if url else None)
            if pmc_url:
                candidates.append(("pmc", pmc_url, _origin(pmc_url)))

        if doi:
            oa_url = await self._get_unpaywall_url(doi)
            if oa_url:
                # Unpaywall 给的多是 publisher 的 PDF 直链；referer 用文章页（原始 url）效果更好
                ref = str(url).strip() if url else _origin(oa_url)
                candidates.append(("unpaywall", oa_url, ref))

        if url:
            raw = str(url).strip()
            if raw and not any(raw == c[1] for c in candidates):
                candidates.append(("direct_url", raw, _origin(raw)))

        if not candidates:
            paper.status = PaperStatus.rejected
            await self.db.commit()
            raise RuntimeError("无法找到任何可用的 PDF 链接（已尝试 arXiv / PMC / Unpaywall / URL）")

        # 文章页 URL —— 失败时附在错误里，前端"打开文章页"按钮用得上
        article_url = str(url).strip() if url else None

        # 依次尝试每个候选，失败则回退到下一个；记录是否遇到 bot 挑战，决定是否走 playwright
        last_err: Exception | None = None
        last_method: str | None = None
        saw_bot_challenge = False
        for method, pdf_url, referer in candidates:
            self.log(f"尝试下载 [{method}] {pdf_url}")
            try:
                path = await self._download_pdf(paper_id, pdf_url, task_id, referer=referer)
            except Exception as e:
                last_err = e
                last_method = method
                if _looks_like_bot_challenge(e):
                    saw_bot_challenge = True
                self.log(f"  ✗ [{method}] 失败：{e}")
                continue

            # 成功
            paper.local_path = str(path.resolve())
            paper.status = PaperStatus.downloaded
            await self.db.commit()
            size = path.stat().st_size
            return {
                "paper_id": paper_id,
                "path": paper.local_path,
                "method": method,
                "size_bytes": size,
                "download": {
                    "phase": "completed",
                    "downloaded_bytes": size,
                    "total_bytes": size,
                    "percent": 100.0,
                },
            }

        # 兜底：如果失败原因是 bot 挑战（HTML/403），用 playwright 模拟真浏览器再试一次
        if saw_bot_challenge:
            # 选最后一个非 arxiv 的候选（publisher 通常是 unpaywall / direct_url）作为目标
            target = next(
                (c for c in reversed(candidates) if c[0] != "arxiv"),
                candidates[-1],
            )
            method, pdf_url, _ = target
            self.log(f"启动 Playwright 兜底 [{method}+pw] {pdf_url}")
            try:
                path = await self._playwright_download(
                    paper_id, pdf_url, task_id, article_url=article_url
                )
                paper.local_path = str(path.resolve())
                paper.status = PaperStatus.downloaded
                await self.db.commit()
                size = path.stat().st_size
                return {
                    "paper_id": paper_id,
                    "path": paper.local_path,
                    "method": f"{method}+playwright",
                    "size_bytes": size,
                    "download": {
                        "phase": "completed",
                        "downloaded_bytes": size,
                        "total_bytes": size,
                        "percent": 100.0,
                    },
                }
            except Exception as e:
                last_err = e
                last_method = f"{method}+playwright"
                self.log(f"  ✗ [playwright] 失败：{e}")

        # 所有候选都失败
        paper.status = PaperStatus.rejected
        await self.db.commit()
        tried = ", ".join(c[0] for c in candidates) + ("(+playwright)" if saw_bot_challenge else "")
        # 把文章 URL 塞到 output_data 里，让前端能给"打开文章页"按钮拿到
        if task_id:
            task = await self.db.get(AgentTask, task_id)
            if task is not None:
                task.output_data = {
                    **(task.output_data or {}),
                    "article_url": article_url,
                    "tried_methods": [c[0] for c in candidates] + (["playwright"] if saw_bot_challenge else []),
                    "bot_challenge": saw_bot_challenge,
                }
                await self.db.commit()
        raise RuntimeError(
            f"PDF 下载失败 [{last_method}]: {last_err}（已尝试 {tried}）"
        ) from last_err
