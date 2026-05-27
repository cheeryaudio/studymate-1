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

_ATOM = "{http://www.w3.org/2005/Atom}"


class SearchAgent(BaseAgent):
    name = "search"

    async def run(self, input: dict) -> dict:
        query = str(input["query"])
        sources = input.get("sources") or ["arxiv", "pubmed"]
        max_results = int(input.get("max_results", 10))

        jobs: list[asyncio.Task[Any]] = []
        if "arxiv" in sources:
            jobs.append(asyncio.create_task(self._search_arxiv(query, max_results)))
        if "semantic_scholar" in sources:
            jobs.append(asyncio.create_task(self._search_semantic_scholar(query, max_results)))
        if "pubmed" in sources:
            jobs.append(asyncio.create_task(self._search_pubmed(query, max_results)))

        all_papers: list[dict[str, Any]] = []
        if jobs:
            results = await asyncio.gather(*jobs, return_exceptions=True)
            for r in results:
                if isinstance(r, list):
                    all_papers.extend(r)
                elif isinstance(r, Exception):
                    self.log(f"子检索失败: {r}")

        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for p in all_papers:
            key = str(p.get("doi") or p.get("arxiv_id") or p.get("title") or "").strip()
            if not key:
                key = str(id(p))
            if key not in seen:
                seen.add(key)
                unique.append(p)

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
        url = (
            f"http://export.arxiv.org/api/query?search_query={q}"
            f"&start=0&max_results={limit}&sortBy=relevance"
        )
        out: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                r = await client.get(url)
                r.raise_for_status()
                self.log(f"arXiv HTTP {r.status_code}, 内容长度 {len(r.text)}")
                root = ET.fromstring(r.text)
        except Exception as e:
            self.log(f"arXiv 检索失败: {e}")
            return out

        for entry in root.findall(f"{_ATOM}entry"):
            title_el = entry.find(f"{_ATOM}title")
            summary_el = entry.find(f"{_ATOM}summary")
            id_el = entry.find(f"{_ATOM}id")
            title = (title_el.text or "").strip().replace("\n", " ")
            abstract = (summary_el.text or "").strip().replace("\n", " ") if summary_el is not None else ""
            raw_id = (id_el.text or "").strip() if id_el is not None else ""
            m = re.search(r"arxiv\.org/abs/([^/]+)", raw_id)
            arxiv_id = m.group(1) if m else raw_id.rsplit("/", 1)[-1]
            authors: list[str] = []
            for a in entry.findall(f"{_ATOM}author"):
                name_el = a.find(f"{_ATOM}name")
                if name_el is not None and name_el.text:
                    authors.append(name_el.text.strip())
            doi = None
            for l in entry.findall(f"{_ATOM}link"):
                if l.get("title") == "doi":
                    href = l.get("href") or ""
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

    async def _search_semantic_scholar(self, query: str, limit: int) -> list[dict[str, Any]]:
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
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get(url, params=params, headers=headers)
                if r.status_code == 429:
                    self.log("Semantic Scholar 限速(429)，跳过")
                    return out
                if r.status_code != 200:
                    self.log(f"Semantic Scholar HTTP {r.status_code}")
                    return out
                data = r.json()
        except Exception as e:
            self.log(f"Semantic Scholar 失败: {e}")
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

    async def _search_pubmed(self, query: str, limit: int) -> list[dict[str, Any]]:
        base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
        out: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=40.0) as client:
                es = await client.get(
                    f"{base}/esearch.fcgi",
                    params={
                        "db": "pubmed",
                        "term": query,
                        "retmax": limit,
                        "retmode": "json",
                    },
                )
                es.raise_for_status()
                id_list = es.json().get("esearchresult", {}).get("idlist") or []
                if not id_list:
                    return out
                ids = ",".join(id_list)
                ef = await client.get(
                    f"{base}/efetch.fcgi",
                    params={"db": "pubmed", "id": ids, "retmode": "xml"},
                )
                ef.raise_for_status()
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
                    name = (fn.text + " " if fn is not None and fn.text else "") + ln.text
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
