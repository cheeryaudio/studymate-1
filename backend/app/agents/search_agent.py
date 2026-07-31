# SearchAgent：并行检索 arXiv / Semantic Scholar / PubMed，去重后返回论文元数据列表。
from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote

import httpx

from app.agents.base import BaseAgent
from app.config import get_settings
from app.utils.retry import retry_async

_ATOM = "{http://www.w3.org/2005/Atom}"

# arXiv 进程内礼貌限速：官方建议请求间隔 ≥3s。用锁串行化间隔计算，显著降低 429。
_arxiv_throttle_lock = asyncio.Lock()
_arxiv_last_request_ts: float = 0.0


async def _arxiv_wait_turn(min_interval: float) -> None:
    """到上次 arXiv 请求满 min_interval 秒前先等待；被软截止取消时锁会自动释放。"""
    global _arxiv_last_request_ts
    if min_interval <= 0:
        return
    async with _arxiv_throttle_lock:
        loop = asyncio.get_running_loop()
        wait = min_interval - (loop.time() - _arxiv_last_request_ts)
        if wait > 0:
            await asyncio.sleep(wait)
        _arxiv_last_request_ts = asyncio.get_running_loop().time()


def _parse_retry_after(value: str | None, default: float) -> float:
    """解析 Retry-After 头（仅处理秒数形式）；无效则回退 default，并夹在 [1, 15]。"""
    if value:
        try:
            return max(1.0, min(15.0, float(value.strip())))
        except (TypeError, ValueError):
            pass
    return default


_PUBMED_STOPWORDS = {
    "the",
    "a",
    "an",
    "of",
    "and",
    "or",
    "for",
    "in",
    "on",
    "to",
    "with",
    "by",
    "as",
    "is",
    "are",
    "be",
    "from",
    "at",
}


def _build_pubmed_query(raw: str) -> str:
    """把 LLM 拼的长关键词串重写成 PubMed 友好的高级语法。

    问题背景：LLM 拼的 query 常含 5+ 关键词 + 多个孤立年份，
    PubMed 用 implicit AND + 把孤立 4 位数解析为 [dp] date 字段，
    导致命中坍塌到 0（实测：``antimicrobial peptide discovery design AI
    deep learning 2023 2024 2025`` → 0；重写后 ~900 命中）。

    重写规则：
    - 已含 PubMed 操作符（AND/OR/NOT 或 ``[xxx]`` 字段）的 query 视为
      手写 advanced query，原样透传，避免破坏用户精心写的检索式
    - 抽 4 位年份 → ``("YYYY"[dp]:"YYYY"[dp])`` 显式 date range
    - 剩余 token 取前 4 个核心主题词做 **AND**（而非旧的「前 2 词当 phrase +
      其余 OR」）。旧法会把 "effects" 这类高频泛词 OR 进来，命中一堆离题论文
      （实测 "CRISPR gene editing off-target effects" 召回到 Lipoprotein(a)
      疗法等无关文）；AND 少量核心词精度高，又不至于像全量 implicit AND
      那样把命中压到 0。
    """
    raw = (raw or "").strip()
    if not raw:
        return raw
    if re.search(r"\[[a-z]+\]|\bAND\b|\bOR\b|\bNOT\b", raw, re.IGNORECASE):
        return raw
    years = sorted({int(y) for y in re.findall(r"\b(19[9]\d|20\d{2})\b", raw)})
    no_year = re.sub(r"\b(19[9]\d|20\d{2})\b", " ", raw)
    no_year = re.sub(r"[,;|/\\]+", " ", no_year)
    tokens = [
        t
        for t in re.split(r"\s+", no_year)
        if t and len(t) >= 2 and t.lower() not in _PUBMED_STOPWORDS
    ]
    if not tokens:
        return raw
    # 取前 4 个核心主题词做 AND（LLM 抽的关键词通常按重要性靠前）；含连字符的
    # 词加引号当短语，避免 PubMed 把 off-target 拆成 off AND target。
    core = [(f'"{t}"' if "-" in t else t) for t in tokens[:4]]
    base = " AND ".join(core)
    if not years:
        return base
    if len(years) == 1:
        date = f'"{years[0]}"[dp]'
    else:
        date = f'("{years[0]}"[dp]:"{years[-1]}"[dp])'
    return f"{base} AND {date}"


def _norm_doi(doi: Any) -> str:
    """归一化 DOI 作为跨源去重主键：去掉 http(s)://(dx.)doi.org/ 前缀并小写。"""
    if not doi:
        return ""
    s = str(doi).strip()
    s = re.sub(r"^https?://(dx\.)?doi\.org/", "", s, flags=re.IGNORECASE)
    return s.strip().lower()


def _norm_title(title: Any) -> str:
    """归一化标题作为去重兜底键：小写 + 去标点 + 压空白。
    用于合并「同题不同 DOI」（如预印本 vs 正式版）这类 DOI 主键漏掉的重复。"""
    s = str(title or "").lower()
    s = re.sub(r"[^a-z0-9一-鿿]+", " ", s)
    return " ".join(s.split())


async def _get_with_retry(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float,
    label: str,
    follow_redirects: bool = False,
) -> httpx.Response:
    """带统一退避重试的 GET：对 429/5xx 自动重试，4xx 等永久错误立即抛。
    返回已 raise_for_status 通过的响应（调用方直接 .json()/.text）。"""
    s = get_settings()

    async def _call() -> httpx.Response:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=follow_redirects
        ) as client:
            r = await client.get(url, params=params, headers=headers)
            r.raise_for_status()
            return r

    return await retry_async(
        _call,
        attempts=max(2, int(s.EXTERNAL_RETRY_ATTEMPTS)),
        base_delay=float(s.EXTERNAL_RETRY_BASE_DELAY),
        max_delay=float(s.EXTERNAL_RETRY_MAX_DELAY),
        label=label,
    )


def _dedup_key(p: dict[str, Any]) -> str:
    """跨源去重主键：归一化 DOI → arXiv id → 标题（依次回退）。"""
    return (
        _norm_doi(p.get("doi"))
        or (str(p.get("arxiv_id")).strip().lower() if p.get("arxiv_id") else "")
        or str(p.get("title") or "").strip().lower()
    )


def _reconstruct_openalex_abstract(inv: dict[str, Any] | None) -> str:
    """OpenAlex 的摘要以 abstract_inverted_index（词→位置列表）形式返回，需还原为正文。"""
    if not isinstance(inv, dict) or not inv:
        return ""
    positions: list[tuple[int, str]] = []
    for word, idxs in inv.items():
        if isinstance(idxs, list):
            for i in idxs:
                if isinstance(i, int):
                    positions.append((i, word))
    if not positions:
        return ""
    positions.sort(key=lambda x: x[0])
    return " ".join(w for _, w in positions)


class SearchAgent(BaseAgent):
    name = "search"

    @staticmethod
    def _has_cjk(text: str) -> bool:
        return any(
            "一" <= ch <= "鿿"  # 中日韩统一表意
            or "぀" <= ch <= "ヿ"  # 日文假名
            or "가" <= ch <= "힣"  # 韩文
            for ch in text
        )

    async def _ensure_english_query(self, query: str) -> str:
        """非英文（含中日韩）query 先用 LLM 抽成英文检索关键词，否则 OpenAlex /
        PubMed / arXiv 召回会严重跑题（这些库主要按英文标题/摘要检索；实测中文
        「图神经网络在药物发现中的应用」→ 召回到水稻病虫害专家系统等离题文）。

        chat 路径已在 _parse_search_request 抽过英文的 query 不含 CJK，会直接跳过、
        零额外开销；这里主要补上搜索任务等不经 chat 抽取的路径。任何失败回退原文。"""
        if not query.strip() or not self._has_cjk(query):
            return query
        try:
            from app.providers import get_llm_provider

            llm = get_llm_provider()
            prompt = (
                "把下面的文献检索意图翻译/提炼成 3-6 个英文学术检索关键词，"
                "只输出空格分隔的英文关键词，不要解释、不要标点、不要换行：\n"
                + query.strip()
            )
            resp = await llm.chat([{"role": "user", "content": prompt}])
            kw = re.sub(r'["""“”\n\r]+', " ", str(resp or ""))
            kw = " ".join(kw.split())
            if kw and not self._has_cjk(kw):
                self.log(f"非英文 query 转检索关键词: {query!r} -> {kw!r}")
                return kw
        except Exception as e:
            self.log(f"query 英文化失败，用原文检索: {e}")
        return query

    async def run(self, input: dict) -> dict:
        query = await self._ensure_english_query(str(input["query"]))
        sources = input.get("sources") or ["openalex", "arxiv", "pubmed"]
        max_results = int(input.get("max_results", 10))

        jobs: list[asyncio.Task[Any]] = []
        if "openalex" in sources:
            jobs.append(asyncio.create_task(self._search_openalex(query, max_results)))
        if "arxiv" in sources:
            jobs.append(asyncio.create_task(self._search_arxiv(query, max_results)))
        if "semantic_scholar" in sources:
            jobs.append(
                asyncio.create_task(self._search_semantic_scholar(query, max_results))
            )
        if "pubmed" in sources:
            jobs.append(asyncio.create_task(self._search_pubmed(query, max_results)))
        if "google_scholar" in sources:
            jobs.append(
                asyncio.create_task(self._search_google_scholar(query, max_results))
            )

        # 各源结果保持独立列表（按 jobs 顺序），用于后续轮询交错合并。
        source_lists: list[list[dict[str, Any]]] = []
        if jobs:
            # 软截止合并：到点未返回的源（如 arXiv 卡超时）直接放弃，先用已完成
            # 源的结果，避免整次搜索被最慢的源拖死。按 jobs 原始顺序收集，保持
            # 轮询交错的源公平性。
            deadline = get_settings().SEARCH_SOURCE_DEADLINE
            done, pending = await asyncio.wait(jobs, timeout=deadline)
            for t in pending:
                t.cancel()
            if pending:
                self.log(
                    f"{len(pending)} 个检索源超过软截止 {deadline}s 未返回，已放弃，"
                    f"先用 {len(done)} 个已完成源的结果"
                )
            for job in jobs:
                if job not in done:
                    continue
                try:
                    r = job.result()
                except asyncio.CancelledError:
                    continue
                except Exception as e:
                    self.log(f"子检索失败: {e}")
                    continue
                if isinstance(r, list):
                    source_lists.append(r)

        # 轮询交错（round-robin）合并：各源轮流贡献一条，避免排在前面的源
        # （如 OpenAlex）独占 max_results 名额、把其它源挤出最终列表。
        # 合并时按 _dedup_key 去重，并用带 oa_url 的重复条目补全已有条目的 OA 信号。
        seen: dict[str, int] = {}
        seen_titles: dict[str, int] = {}
        unique: list[dict[str, Any]] = []

        def _merge_oa(idx: int, p: dict[str, Any]) -> None:
            if p.get("oa_url") and not unique[idx].get("oa_url"):
                for f in ("oa_url", "oa_status", "oa_host_type"):
                    if p.get(f):
                        unique[idx][f] = p[f]

        def _absorb(p: dict[str, Any]) -> None:
            key = _dedup_key(p)
            tkey = _norm_title(p.get("title"))
            # 主键（DOI/arxiv/title）命中 → 合并 OA 信号
            if key and key in seen:
                _merge_oa(seen[key], p)
                return
            # 主键不同但标题相同（同题不同 DOI，如预印本 vs 正式版）→ 也按标题合并
            if tkey and tkey in seen_titles:
                _merge_oa(seen_titles[tkey], p)
                return
            idx = len(unique)
            unique.append(p)
            if key:
                seen[key] = idx
            if tkey:
                seen_titles[tkey] = idx

        col = 0
        while len(unique) < max_results:
            progressed = False
            for lst in source_lists:
                if col < len(lst):
                    progressed = True
                    _absorb(lst[col])
                    if len(unique) >= max_results:
                        break
            if not progressed:
                break
            col += 1

        return {"papers": unique[:max_results]}

    async def _search_arxiv(self, query: str, limit: int) -> list[dict[str, Any]]:
        # 用 ti+abs 组合检索（题目和摘要），比 all: 严格得多 ——
        # all: 会把参考文献、致谢里出现关键词的论文也拉进来，造成大量假阳性。
        # 把多词 query 拆成 token AND 组合，每个 token 至少出现在 title 或 abstract。
        tokens = [t for t in re.split(r"[^A-Za-z0-9\-]+", query) if len(t) > 2]
        # arXiv 的 search_query 语法：(ti:foo OR abs:foo) AND (ti:bar OR abs:bar)
        if tokens:
            terms = " AND ".join(f"(ti:{t} OR abs:{t})" for t in tokens[:8])
            q = quote(terms)
        else:
            q = quote(f"all:{query}")
        settings = get_settings()
        base = (settings.ARXIV_API_BASE or "http://export.arxiv.org/api/query").rstrip(
            "?"
        )
        url = f"{base}?search_query={q}&start=0&max_results={limit}&sortBy=relevance"
        proxy = (settings.ARXIV_PROXY or "").strip() or None
        min_interval = float(
            getattr(settings, "ARXIV_MIN_INTERVAL_SECONDS", 3.0) or 0.0
        )
        out: list[dict[str, Any]] = []
        # arXiv 瞬时 429/5xx 较常见（官方建议请求间隔 ≥3s）。礼貌限速 + 重试（尊重
        # Retry-After），并可经 ARXIV_PROXY 走能绕开 IP 限速的出口。
        text: str | None = None
        try:
            # 超时压到 8s：本机 IP 常被 arXiv 持续 429，30s 超时会把整次多源搜索
            # 拖到 30s+（其它源 <1s 就好了）。配合 run() 的软截止，慢源直接放弃。
            client_kwargs: dict[str, Any] = {"timeout": 8.0, "follow_redirects": True}
            if proxy:
                client_kwargs["proxy"] = proxy
            async with httpx.AsyncClient(**client_kwargs) as client:
                for attempt in range(3):
                    await _arxiv_wait_turn(min_interval)
                    r = await client.get(url)
                    if r.status_code == 200:
                        text = r.text
                        self.log(f"arXiv HTTP 200, 内容长度 {len(text)}")
                        break
                    if r.status_code in (429, 500, 502, 503) and attempt < 2:
                        backoff = _parse_retry_after(
                            r.headers.get("Retry-After"), default=max(3.0, min_interval)
                        )
                        self.log(
                            f"arXiv HTTP {r.status_code}，{backoff:.0f}s 后重试"
                            f"（第 {attempt + 1}/2 次）"
                        )
                        await asyncio.sleep(backoff)
                        continue
                    r.raise_for_status()
                    break
            if text is None:
                self.log(
                    "arXiv 检索失败：重试后仍未拿到结果（可配 ARXIV_PROXY/ARXIV_API_BASE 绕开 IP 限速）"
                )
                return out
            root = ET.fromstring(text)
        except Exception as e:
            self.log(f"arXiv 检索失败: {e}")
            return out

        for entry in root.findall(f"{_ATOM}entry"):
            title_el = entry.find(f"{_ATOM}title")
            summary_el = entry.find(f"{_ATOM}summary")
            id_el = entry.find(f"{_ATOM}id")
            title = (title_el.text or "").strip().replace("\n", " ")
            abstract = (
                (summary_el.text or "").strip().replace("\n", " ")
                if summary_el is not None
                else ""
            )
            raw_id = (id_el.text or "").strip() if id_el is not None else ""
            m = re.search(r"arxiv\.org/abs/([^/]+)", raw_id)
            arxiv_id = m.group(1) if m else raw_id.rsplit("/", 1)[-1]
            authors: list[str] = []
            for a in entry.findall(f"{_ATOM}author"):
                name_el = a.find(f"{_ATOM}name")
                if name_el is not None and name_el.text:
                    authors.append(name_el.text.strip())
            doi = None
            for link_el in entry.findall(f"{_ATOM}link"):
                if link_el.get("title") == "doi":
                    href = link_el.get("href") or ""
                    if "doi.org/" in href:
                        doi = href.rsplit("doi.org/", 1)[-1]
            out.append(
                {
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "arxiv_id": arxiv_id,
                    "url": f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else raw_id,
                    "doi": doi,
                    "source": "arxiv",
                }
            )
        self.log(f"arXiv 命中 {len(out)} 条")
        return out

    async def _search_semantic_scholar(
        self, query: str, limit: int
    ) -> list[dict[str, Any]]:
        url = "https://api.semanticscholar.org/graph/v1/paper/search"
        params = {
            "query": query,
            "limit": limit,
            "fields": "title,authors,abstract,externalIds,url,year",
        }
        out: list[dict[str, Any]] = []
        settings = get_settings()
        api_key = (settings.SEMANTIC_SCHOLAR_API_KEY or "").strip()
        headers: dict[str, str] = {}
        if api_key:
            headers["x-api-key"] = api_key
        try:
            r = await _get_with_retry(
                url,
                params=params,
                headers=headers,
                timeout=15.0,
                label="semantic_scholar",
            )
            data = r.json()
        except Exception as e:
            self.log(f"Semantic Scholar 重试后仍失败: {e}")
            return out

        for item in data.get("data") or []:
            authors = []
            for a in item.get("authors") or []:
                if isinstance(a, dict) and a.get("name"):
                    authors.append(str(a["name"]))
            ext = item.get("externalIds") or {}
            doi = ext.get("DOI")
            arxiv_id = ext.get("ArXiv")
            out.append(
                {
                    "title": str(item.get("title") or ""),
                    "authors": authors,
                    "abstract": str(item.get("abstract") or ""),
                    "arxiv_id": arxiv_id,
                    "doi": doi,
                    "url": str(item.get("url") or ""),
                    "source": "semantic_scholar",
                }
            )
        self.log(f"Semantic Scholar 命中 {len(out)} 条")
        return out

    async def _search_openalex(self, query: str, limit: int) -> list[dict[str, Any]]:
        """OpenAlex 全学科检索（2.5亿+ 作品）。直接返回 OA 状态与 PDF 直链，
        因此在搜索阶段即可标注可下载性，无需每篇再打 Unpaywall。"""
        url = "https://api.openalex.org/works"
        settings = get_settings()
        params: dict[str, Any] = {
            "search": query,
            "per_page": max(1, min(limit, 50)),
            # 只取需要的字段，减小响应体
            "select": (
                "id,doi,title,publication_year,authorships,"
                "abstract_inverted_index,primary_location,best_oa_location,open_access"
            ),
        }
        mailto = (settings.OPENALEX_MAILTO or "").strip()
        if mailto:
            params["mailto"] = mailto
        headers: dict[str, str] = {}
        api_key = (settings.OPENALEX_API_KEY or "").strip()
        if api_key:
            params["api_key"] = api_key
        out: list[dict[str, Any]] = []
        try:
            r = await _get_with_retry(
                url, params=params, headers=headers, timeout=20.0, label="openalex"
            )
            data = r.json()
        except Exception as e:
            self.log(f"OpenAlex 重试后仍失败: {e}")
            return out

        for item in data.get("results") or []:
            authors: list[str] = []
            for a in item.get("authorships") or []:
                if isinstance(a, dict):
                    au = a.get("author") or {}
                    name = au.get("display_name")
                    if name:
                        authors.append(str(name))
            doi = item.get("doi")  # OpenAlex 返回形如 https://doi.org/10.xxxx
            abstract = _reconstruct_openalex_abstract(
                item.get("abstract_inverted_index")
            )

            oa = item.get("open_access") or {}
            best = item.get("best_oa_location") or {}
            primary = item.get("primary_location") or {}
            is_oa = bool(oa.get("is_oa"))
            oa_pdf = None
            oa_host_type = None
            if isinstance(best, dict):
                oa_pdf = best.get("pdf_url") or best.get("landing_page_url")
                src = best.get("source") or {}
                if isinstance(src, dict):
                    oa_host_type = src.get("type")  # 如 repository / journal
            landing = None
            if isinstance(primary, dict):
                landing = primary.get("landing_page_url")

            out.append(
                {
                    "title": str(item.get("title") or ""),
                    "authors": authors,
                    "abstract": abstract,
                    "doi": doi,
                    "arxiv_id": None,
                    "url": landing or (doi or ""),
                    "source": "openalex",
                    # —— OA 信号（供下游 download_risk 直接复用，省一次 Unpaywall 往返）——
                    "oa_status": "open" if is_oa else ("closed" if oa else "unknown"),
                    "oa_url": oa_pdf if is_oa else None,
                    "oa_host_type": (
                        "repository"
                        if oa_host_type == "repository"
                        else "publisher" if oa_host_type else None
                    ),
                }
            )
        self.log(f"OpenAlex 命中 {len(out)} 条")
        return out

    async def _search_google_scholar(
        self, query: str, limit: int
    ) -> list[dict[str, Any]]:
        """Google Scholar 经 SerpApi 转售接口检索（用户自带 key，按查询计费）。
        Scholar 无官方 API，此处依赖 SerpApi 承担抓取；未配置 key 时静默跳过。"""
        settings = get_settings()
        api_key = (settings.SERPAPI_KEY or "").strip()
        if not api_key:
            self.log("Google Scholar 跳过：未配置 SERPAPI_KEY")
            return []
        url = "https://serpapi.com/search.json"
        params = {
            "engine": "google_scholar",
            "q": query,
            "num": max(1, min(limit, 20)),
            "api_key": api_key,
        }
        out: list[dict[str, Any]] = []
        try:
            # 401(key 无效) 等 4xx 不会重试；429/5xx 退避重试。
            r = await _get_with_retry(
                url, params=params, timeout=30.0, label="google_scholar"
            )
            data = r.json()
        except Exception as e:
            self.log(f"Google Scholar 失败: {e}")
            return out

        for item in data.get("organic_results") or []:
            pub = item.get("publication_info") or {}
            authors: list[str] = []
            for a in pub.get("authors") or []:
                if isinstance(a, dict) and a.get("name"):
                    authors.append(str(a["name"]))
            # 没有结构化作者时，从 summary（"作者 - 期刊, 年 - 出版方"）粗取
            if not authors and isinstance(pub.get("summary"), str):
                head = pub["summary"].split(" - ")[0]
                authors = [t.strip() for t in head.split(",") if t.strip()][:6]
            # OA PDF：resources 里 file_format == PDF 的直链
            oa_url = None
            for res in item.get("resources") or []:
                if (
                    isinstance(res, dict)
                    and (res.get("file_format") or "").upper() == "PDF"
                    and res.get("link")
                ):
                    oa_url = str(res["link"])
                    break
            out.append(
                {
                    "title": str(item.get("title") or ""),
                    "authors": authors,
                    "abstract": str(item.get("snippet") or ""),
                    "doi": None,  # Scholar 一般不直接给 DOI
                    "arxiv_id": None,
                    "url": str(item.get("link") or ""),
                    "source": "google_scholar",
                    # Scholar 不可靠区分闭源；有 PDF 直链则视为可下，否则未知交由用户决定
                    "oa_status": "open" if oa_url else "unknown",
                    "oa_url": oa_url,
                    "oa_host_type": None,
                }
            )
        self.log(f"Google Scholar 命中 {len(out)} 条")
        return out

    async def _search_pubmed(self, query: str, limit: int) -> list[dict[str, Any]]:
        base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
        out: list[dict[str, Any]] = []
        # LLM 拼的长 query（5+ token + 跨多年枚举）在 PubMed 的 implicit AND + date token
        # 解析下会坍塌到 0 命中。重写为 phrase + OR 组合 + 显式 date range。
        term = _build_pubmed_query(query)
        if term != query:
            self.log(f"PubMed query rewrite: {query!r} -> {term!r}")
        try:
            es = await _get_with_retry(
                f"{base}/esearch.fcgi",
                params={
                    "db": "pubmed",
                    "term": term,
                    "retmax": limit,
                    "retmode": "json",
                },
                timeout=40.0,
                label="pubmed_esearch",
            )
            id_list = es.json().get("esearchresult", {}).get("idlist") or []
            if not id_list:
                return out
            ids = ",".join(id_list)
            ef = await _get_with_retry(
                f"{base}/efetch.fcgi",
                params={"db": "pubmed", "id": ids, "retmode": "xml"},
                timeout=40.0,
                label="pubmed_efetch",
            )
            xml_text = ef.text
        except Exception as e:
            self.log(f"PubMed 失败: {e}")
            return out

        root = ET.fromstring(xml_text)
        for article in root.findall(".//PubmedArticle"):
            title_el = article.find(".//ArticleTitle")
            title = "".join(title_el.itertext()).strip() if title_el is not None else ""
            abstract_parts: list[str] = []
            abs_root = article.find(".//Abstract")
            if abs_root is not None:
                for at in abs_root.findall("AbstractText"):
                    abstract_parts.append("".join(at.itertext()).strip())
            abstract = "\n".join(abstract_parts)
            authors: list[str] = []
            for al in article.findall(".//Author"):
                fn = al.find("ForeName")
                ln = al.find("LastName")
                if ln is not None and ln.text:
                    name = (
                        fn.text + " " if fn is not None and fn.text else ""
                    ) + ln.text
                    authors.append(name.strip())
            doi = None
            for aid in article.findall(".//ArticleId"):
                if aid.get("IdType") == "doi" and aid.text:
                    doi = aid.text.strip()
                    break
            pmid_el = article.find(".//PMID")
            pmid = pmid_el.text if pmid_el is not None else None
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else ""
            out.append(
                {
                    "title": title,
                    "authors": authors,
                    "abstract": abstract,
                    "doi": doi,
                    "arxiv_id": None,
                    "url": url,
                    "source": "pubmed",
                }
            )
        self.log(f"PubMed 命中 {len(out)} 条")
        return out
