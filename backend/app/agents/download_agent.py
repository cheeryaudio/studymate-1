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
from app.utils.retry import retry_async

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
        return {
            "oa_status": "open",
            "oa_url": None,
            "host_type": "repository",
            "license": None,
        }

    if not doi or not str(doi).strip():
        return {
            "oa_status": "unknown",
            "oa_url": None,
            "host_type": None,
            "license": None,
        }

    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(doi).strip(), flags=re.I).strip()
    if not d:
        return {
            "oa_status": "unknown",
            "oa_url": None,
            "host_type": None,
            "license": None,
        }

    url = f"{_UNPAYWALL}/{_quote_doi(d)}"
    params = {"email": "studymate@research.tool"}

    async def _call():
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers={"User-Agent": _API_UA}
        ) as client:
            r = await client.get(url, params=params)
            r.raise_for_status()  # 404/4xx 立即抛(→unknown)，429/5xx 交给 retry_async
            return r.json()

    try:
        data = await retry_async(
            _call, attempts=3, base_delay=1.0, max_delay=8.0, label="unpaywall"
        )
    except Exception:
        # 未收录(404)/限流重试后仍失败/网络错误 → 统一按 unknown 处理，不阻断下载流程
        return {
            "oa_status": "unknown",
            "oa_url": None,
            "host_type": None,
            "license": None,
        }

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
    return "下载内容不是有效 PDF" in msg and "<" in msg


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


def _pmc_article_landing_url(pmc_link: str) -> str:
    """规范化 PMC ID 为 landing page URL。"""
    p = str(pmc_link).strip().upper()
    if p.startswith("PMC"):
        part = p
    else:
        part = f"PMC{pmc_link.strip()}"
    return f"https://pmc.ncbi.nlm.nih.gov/articles/{part}/"


# 抽 `<meta name="citation_pdf_url" content="...">` 里真正的 PDF 链接（含文件名）。
# NCBI 不带文件名的 `/pdf/` 现在只返回 article landing，必须从 meta 解析。
_PMC_PDF_META_RE = re.compile(
    r"""<meta\s+name=["']citation_pdf_url["']\s+content=["']([^"']+)["']""",
    re.IGNORECASE,
)


def _extract_pmcid(s: str | None) -> str | None:
    """从 URL / 字符串里抽 PMC 数字 ID（不带 `PMC` 前缀）。"""
    if not s:
        return None
    m = re.search(r"PMC(\d+)", str(s), re.IGNORECASE)
    return m.group(1) if m else None


def _publisher_pdf_guesses(doi: str | None) -> list[tuple[str, str]]:
    """已知 publisher 的 DOI → PDF 直链规则。Unpaywall 经常给不出 url_for_pdf
    时作为兜底候选 —— 不能保证 200，但能给 playwright 一个明确目标，
    比让它扫 publisher landing 找 PDF 链接靠谱。

    返回 ``[(method_tag, url), ...]``。
    """
    if not doi:
        return []
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", str(doi).strip(), flags=re.I).strip()
    if not d:
        return []
    out: list[tuple[str, str]] = []
    # Wiley: 10.1002/* — pdfdirect 是 Wiley 自家的"直接下载 PDF"端点
    if d.startswith("10.1002/"):
        out.append(
            ("publisher-wiley", f"https://onlinelibrary.wiley.com/doi/pdfdirect/{d}")
        )
    # Nature: 10.1038/* — DOI 后段就是 article id；nature.com PDF 链接固定
    if d.startswith("10.1038/"):
        article = d.split("/", 1)[1]
        out.append(
            ("publisher-nature", f"https://www.nature.com/articles/{article}.pdf")
        )
    # MDPI: 10.3390/* — DOI 后段含 journal+pii；MDPI 用 /pdf 后缀
    if d.startswith("10.3390/"):
        article = d.split("/", 1)[1]
        out.append(("publisher-mdpi", f"https://www.mdpi.com/{article}/pdf"))
    # Frontiers: 10.3389/* — 跳到 frontiersin.org/articles/<doi>/pdf
    if d.startswith("10.3389/"):
        out.append(
            ("publisher-frontiers", f"https://www.frontiersin.org/articles/{d}/pdf")
        )
    return out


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
        previous = (
            (task.output_data or {}).get("download")
            if isinstance(task.output_data, dict)
            else None
        )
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

    async def _resolve_pmc_pdf_from_landing(self, pmcid_raw: str) -> str | None:
        """返回 PMC article 的 PDF URL。

        优先策略：访问 article landing page，从 ``<meta name="citation_pdf_url">``
        解析含文件名的真链（如 `/pdf/ADVS-13-e16470.pdf`）。

        Fallback：如果 landing 被 NCBI 反爬挡了（间歇性返回 Google reCAPTCHA
        validation page，约 21 KB），退回到不带文件名的 `/pdf/` URL —— 让
        playwright PoW 路径加载它；浏览器跑完 PoW JS 后会被 NCBI 自动
        redirect 到真 PDF。

        NCBI 对 PMC PDF 直链上了 Proof-of-Work 反爬（``cloudpmc-viewer-pow``
        cookie），httpx 直接拿到的是 1.8 KB challenge HTML —— 必须走 playwright。
        """
        pmcid_norm = pmcid_raw.strip().upper()
        if not pmcid_norm.startswith("PMC"):
            pmcid_norm = f"PMC{pmcid_norm}"
        default_pdf = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid_norm}/pdf/"
        landing = _pmc_article_landing_url(pmcid_raw)
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers=_browser_headers(referer=_origin(landing)),
            ) as client:
                r = await client.get(landing)
                if r.status_code == 200:
                    m = _PMC_PDF_META_RE.search(r.text)
                    if m:
                        return m.group(1).strip()
                    self.log(
                        f"PMC landing 未找到 citation_pdf_url meta "
                        f"(NCBI 反爬触发？len={len(r.text)}) → 回退 /pdf/ 兜底"
                    )
                else:
                    self.log(f"PMC landing HTTP {r.status_code} → 回退 /pdf/ 兜底")
        except Exception as e:
            self.log(f"PMC landing 解析失败 {landing}: {e} → 回退 /pdf/ 兜底")
        # 兜底：让 playwright 走 PoW 拿到真 PDF
        return default_pdf

    async def _get_pmc_pdf_url(
        self, _doi: str | None, pubmed_url: str | None
    ) -> str | None:
        """PubMed → NCBI elink(pmc, linkname=pubmed_pmc) → PMC landing → 真 PDF URL；
        失败返回 None。

        ⚠ elink 必须带 linkname=pubmed_pmc，否则返回的是"引用本文的 PMC 论文列表"，方向反了。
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
                # elink 偶尔在错误时返回 XML 错误页而非 JSON
                try:
                    data = r.json()
                except Exception:
                    self.log(f"PMC elink 返回非 JSON pmid={pmid}: {r.text[:120]}")
                    return None
        except Exception as e:
            self.log(f"PMC elink 失败 pmid={pmid}: {e}")
            return None

        pmc_raw = _parse_pmc_id_from_elink(data, pmid)
        if not pmc_raw:
            return None
        return await self._resolve_pmc_pdf_from_landing(pmc_raw)

    async def _get_unpaywall_candidates(
        self, doi: str | None
    ) -> list[tuple[str, str, str | None]]:
        """查 Unpaywall 返回**多个**候选下载 URL，按可下载性优先级排序：

        1. PMC repository location → 解析 landing 拿真 PDF URL（NIH 自家，比 publisher 友好）
        2. 任何 location 有 ``url_for_pdf`` 的（仓库或 publisher 的 PDF 直链）
        3. best_oa_location.url 作为兜底（多是 publisher landing，靠 playwright 兜底）

        返回 ``[(method_tag, url, referer), ...]``，main loop 会按顺序逐个尝试。
        旧的 ``_get_unpaywall_url`` 只看 ``best_oa_location`` 经常错过 PMC 候选。
        """
        if not doi or not str(doi).strip():
            return []
        d = re.sub(
            r"^https?://(dx\.)?doi\.org/", "", str(doi).strip(), flags=re.I
        ).strip()
        if not d:
            return []
        url = f"{_UNPAYWALL}/{_quote_doi(d)}"
        params = {"email": "studymate@research.tool"}
        try:
            async with httpx.AsyncClient(
                timeout=30.0, follow_redirects=True, headers={"User-Agent": _API_UA}
            ) as client:
                r = await client.get(url, params=params)
                if r.status_code != 200:
                    self.log(f"Unpaywall HTTP {r.status_code} doi={d}")
                    return []
                data = r.json()
        except Exception as e:
            self.log(f"Unpaywall 失败 doi={d}: {e}")
            return []

        out: list[tuple[str, str, str | None]] = []
        seen: set[str] = set()

        def _add(method: str, u: str | None, referer: str | None) -> None:
            if not u or not isinstance(u, str):
                return
            u = u.strip()
            if not u or u in seen:
                return
            seen.add(u)
            out.append((method, u, referer))

        locations: list[dict] = []
        best = data.get("best_oa_location")
        if isinstance(best, dict):
            locations.append(best)
        for loc in data.get("oa_locations") or []:
            if isinstance(loc, dict):
                locations.append(loc)

        # 第 1 优先：PMC repository（NIH 自家，最友好；但 PoW 兜底走 playwright）
        for loc in locations:
            loc_url = str(loc.get("url") or "")
            if (
                "pmc.ncbi.nlm.nih.gov" not in loc_url
                and "ncbi.nlm.nih.gov/pmc" not in loc_url
            ):
                continue
            pmcid = _extract_pmcid(loc_url)
            if not pmcid:
                continue
            pdf_real = await self._resolve_pmc_pdf_from_landing(pmcid)
            if pdf_real:
                _add("unpaywall-pmc", pdf_real, _pmc_article_landing_url(pmcid))

        # 第 2 优先：任何 location 有 url_for_pdf 的（直链）
        for loc in locations:
            pdf_u = loc.get("url_for_pdf")
            if pdf_u:
                ref = loc.get("url") or _origin(str(pdf_u))
                _add("unpaywall", str(pdf_u), ref)

        # 第 3 优先：best_oa_location 的 landing url 兜底（publisher landing 通常需 playwright）
        if isinstance(best, dict):
            best_url = best.get("url")
            if best_url:
                _add("unpaywall-landing", str(best_url), _origin(str(best_url)))

        return out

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
            r = await session.get(
                pdf_url, headers=headers, allow_redirects=True, stream=True
            )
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

        is_pmc = "pmc.ncbi.nlm.nih.gov" in pdf_url or "ncbi.nlm.nih.gov/pmc" in pdf_url

        async with async_playwright() as p:
            # 新版 headless（headless="new"）跑 ESM/SubtleCrypto/WebWorker
            # 更接近 headed，PMC 的 PoW JS 需要这些 API 才能解 challenge。
            # 老的 headless=True 在 PoW 路径下经常算不出 hash。
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            try:
                context = await browser.new_context(
                    user_agent=_BROWSER_UA,
                    accept_downloads=True,
                    viewport={"width": 1280, "height": 800},
                    locale="en-US",
                    # 部分反爬识别 navigator.webdriver；隐藏
                    bypass_csp=True,
                )
                # 隐藏 webdriver 标识，让 PMC PoW JS 不被 abort
                await context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                )
                page = await context.new_page()

                # 1) 先访问文章页（用 url 作为 article_url 时同样有效）
                #    这一步让 Akamai 把 bm_sv / bm_sz / ak_bmsc cookies set 给浏览器
                if article_url:
                    try:
                        await page.goto(
                            article_url, wait_until="domcontentloaded", timeout=30000
                        )
                        # 给 JS 挑战留点时间执行
                        try:
                            await page.wait_for_load_state("networkidle", timeout=8000)
                        except Exception:
                            pass
                    except Exception as e:
                        self.log(f"playwright 访问文章页失败（继续尝试 PDF）：{e}")

                # PMC 现在对 PDF 直链上了 Proof-of-Work challenge —— httpx 和
                # context.request 都跑不动 JS，必须用 page.goto 让浏览器执行
                # PoW JS（4 位前导零 hash），写入 `cloudpmc-viewer-pow` cookie，
                # 然后才能用 context.request fetch PDF。
                #
                # 策略：访问 PDF URL 拿 challenge interstitial → 等 JS 跑完写 cookie
                # → 浏览器自动 reload 到真 PDF，但我们不等渲染（PDF document 不会
                # 有正常 load event），而是用 wait_until="commit" + 轮询 cookie。
                if is_pmc:
                    self.log(f"playwright PMC PoW 预热: {pdf_url}")
                    try:
                        # commit 只等导航开始；PDF body 由浏览器后续异步处理，
                        # 不会因为 PDF document 没 load 事件而卡 60 秒
                        await page.goto(pdf_url, wait_until="commit", timeout=20000)
                    except Exception as e:
                        msg = str(e).lower()
                        if "download" not in msg and "aborted" not in msg:
                            self.log(f"playwright PoW goto 异常（继续）：{e}")
                    # 给 PoW JS 一点时间下载 + 执行（CDN 加载 + 算 hash）
                    deadline = time.monotonic() + 45.0
                    pow_set = False
                    while time.monotonic() < deadline:
                        try:
                            cookies = await context.cookies()
                        except Exception:
                            break
                        if any(c.get("name") == "cloudpmc-viewer-pow" for c in cookies):
                            pow_set = True
                            break
                        try:
                            await page.wait_for_timeout(750)
                        except Exception:
                            break
                    if pow_set:
                        self.log("playwright PMC PoW cookie 已设置，开始 fetch PDF")
                    else:
                        self.log(
                            "playwright 等待 PMC PoW cookie 超时（继续尝试 fetch）"
                        )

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
                    self.log(
                        f"playwright 第一次拿到非 PDF（ct={ct}, head={body[:8]!r}），重试..."
                    )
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
                    (
                        "arxiv",
                        f"https://arxiv.org/pdf/{aid}.pdf",
                        f"https://arxiv.org/abs/{aid}",
                    )
                )

        if source_raw == "pubmed":
            pmc_url = await self._get_pmc_pdf_url(doi, str(url) if url else None)
            if pmc_url:
                candidates.append(("pmc", pmc_url, _origin(pmc_url)))

        if doi:
            article_ref = str(url).strip() if url else None
            for method, pdf_url, ref in await self._get_unpaywall_candidates(doi):
                if any(pdf_url == c[1] for c in candidates):
                    continue
                # 文章页 referer 比 location url 更稳定（publisher 防 hotlinking）
                candidates.append((method, pdf_url, article_ref or ref))
            # 已知 publisher 的 PDF 直链兜底（Unpaywall 经常缺 url_for_pdf）
            for method, pdf_url in _publisher_pdf_guesses(doi):
                if any(pdf_url == c[1] for c in candidates):
                    continue
                candidates.append((method, pdf_url, _origin(pdf_url)))

        if url:
            raw = str(url).strip()
            if raw and not any(raw == c[1] for c in candidates):
                candidates.append(("direct_url", raw, _origin(raw)))

        if not candidates:
            paper.status = PaperStatus.rejected
            await self.db.commit()
            raise RuntimeError(
                "无法找到任何可用的 PDF 链接（已尝试 arXiv / PMC / Unpaywall / URL）"
            )

        # 文章页 URL —— 失败时附在错误里，前端"打开文章页"按钮用得上
        article_url = str(url).strip() if url else None

        # 依次尝试每个候选，失败则回退到下一个；记录是否遇到 bot 挑战，决定是否走 playwright
        last_err: Exception | None = None
        last_method: str | None = None
        saw_bot_challenge = False
        for method, pdf_url, referer in candidates:
            self.log(f"尝试下载 [{method}] {pdf_url}")
            try:
                path = await self._download_pdf(
                    paper_id, pdf_url, task_id, referer=referer
                )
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

        # 兜底：用 playwright 按候选顺序逐个再试一次。
        # 之前只挑"最后一个非 arxiv 候选"，结果在 PubMed 文章里永远选中
        # `direct_url=pubmed-landing`，把更靠谱的 PMC / publisher 直链全跳过。
        # 现在按 candidates 顺序逐个 playwright，PMC（已加 PoW 等待）优先。
        if saw_bot_challenge:
            pw_targets = [(m, u, r) for (m, u, r) in candidates if m != "arxiv"]
            for method, pdf_url, ref in pw_targets:
                self.log(f"启动 Playwright 兜底 [{method}+pw] {pdf_url}")
                try:
                    path = await self._playwright_download(
                        paper_id,
                        pdf_url,
                        task_id,
                        article_url=ref or article_url,
                    )
                except Exception as e:
                    last_err = e
                    last_method = f"{method}+playwright"
                    self.log(f"  ✗ [{method}+playwright] 失败：{e}")
                    continue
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

        # 所有候选都失败
        paper.status = PaperStatus.rejected
        await self.db.commit()
        tried = ", ".join(c[0] for c in candidates) + (
            "(+playwright)" if saw_bot_challenge else ""
        )
        # 把文章 URL 塞到 output_data 里，让前端能给"打开文章页"按钮拿到
        if task_id:
            task = await self.db.get(AgentTask, task_id)
            if task is not None:
                task.output_data = {
                    **(task.output_data or {}),
                    "article_url": article_url,
                    "tried_methods": [c[0] for c in candidates]
                    + (["playwright"] if saw_bot_challenge else []),
                    "bot_challenge": saw_bot_challenge,
                }
                await self.db.commit()
        raise RuntimeError(
            f"PDF 下载失败 [{last_method}]: {last_err}（已尝试 {tried}）"
        ) from last_err
