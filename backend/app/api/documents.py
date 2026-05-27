# 论文写作：Document / DocumentSection / DocumentCitation 的 CRUD，
# 以及两个智能动作：建议引用（向量检索）、润色（LLM）。
from __future__ import annotations

import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, llm_is_ready
from app.database import get_db
from app.models.document import Document, DocumentCitation, DocumentSection
from app.models.paper import Paper
from app.models.workspace import Workspace
from app.providers import get_llm_provider
from app.rag.retriever import Retriever

router = APIRouter()


DEFAULT_SECTIONS = [
    ("abstract", "摘要"),
    ("intro", "引言"),
    ("related", "相关工作"),
    ("body", "正文"),
    ("discussion", "总结与展望"),
    ("acknowledgement", "致谢"),
    ("references", "参考文献"),
]


class SectionOut(BaseModel):
    id: str
    kind: str
    title: str
    order_index: int
    content: str
    updated_at: Optional[str] = None


class CitationOut(BaseModel):
    id: str
    paper_id: str
    number: int
    title: str = ""
    authors: list[str] = Field(default_factory=list)
    year: Optional[int] = None
    arxiv_id: Optional[str] = None
    doi: Optional[str] = None


class DocumentOut(BaseModel):
    id: str
    workspace_id: str
    title: str
    sections: list[SectionOut] = Field(default_factory=list)
    citations: list[CitationOut] = Field(default_factory=list)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class DocumentSummary(BaseModel):
    id: str
    workspace_id: str
    title: str
    section_count: int = 0
    citation_count: int = 0
    updated_at: Optional[str] = None


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    total: int


class DocumentCreateBody(BaseModel):
    workspace_id: str
    title: str = "未命名论文"
    use_template: bool = True


class DocumentUpdateBody(BaseModel):
    title: Optional[str] = None


class SectionCreateBody(BaseModel):
    kind: str = "custom"
    title: str = ""
    content: str = ""
    order_index: Optional[int] = None


class SectionUpdateBody(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    order_index: Optional[int] = None


class SuggestCitationsBody(BaseModel):
    selection_text: str
    top_k: int = Field(default=5, ge=1, le=15)
    # rerank 分数阈值；低于此分的候选视为不相关，直接不返回。
    # 0.01 是经验值：rerank 分数典型 0.7+ 是强相关，0.05- 几乎是噪音。
    min_score: float = Field(default=0.01, ge=0.0, le=1.0)


class CitationCandidate(BaseModel):
    paper_id: str
    score: float
    title: str
    authors: list[str] = Field(default_factory=list)
    year: Optional[int] = None
    arxiv_id: Optional[str] = None
    doi: Optional[str] = None
    matched_text: str = ""
    in_workspace: bool = False


class SuggestCitationsResponse(BaseModel):
    candidates: list[CitationCandidate]


class CitationAddBody(BaseModel):
    paper_id: str


class PolishBody(BaseModel):
    selection_text: str
    instruction: Optional[str] = None


class PolishResponse(BaseModel):
    original: str
    polished: str


def _parse_authors(raw) -> list[str]:
    """与前端 parseAuthors 一致：JSON 数组 / 逗号 / 中文分隔符。"""
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if x]
    s = str(raw).strip()
    if not s:
        return []
    try:
        import json

        j = json.loads(s)
        if isinstance(j, list):
            return [str(x).strip() for x in j if x]
    except Exception:
        pass
    import re

    return [x.strip() for x in re.split(r"[,;，、]", s) if x.strip()]


async def _load_sections(session: AsyncSession, doc_id: str) -> list[SectionOut]:
    rs = await session.execute(
        select(DocumentSection)
        .where(DocumentSection.doc_id == doc_id)
        .order_by(DocumentSection.order_index.asc(), DocumentSection.created_at.asc())
    )
    return [
        SectionOut(
            id=s.id,
            kind=s.kind,
            title=s.title,
            order_index=int(s.order_index or 0),
            content=s.content or "",
            updated_at=s.updated_at.isoformat() if s.updated_at else None,
        )
        for s in rs.scalars().all()
    ]


async def _load_citations(session: AsyncSession, doc_id: str) -> list[CitationOut]:
    rs = await session.execute(
        select(DocumentCitation, Paper)
        .join(Paper, Paper.id == DocumentCitation.paper_id)
        .where(DocumentCitation.doc_id == doc_id)
        .order_by(DocumentCitation.number.asc())
    )
    out = []
    for cit, paper in rs.all():
        year = None
        if paper.created_at:
            year = paper.created_at.year
        out.append(
            CitationOut(
                id=cit.id,
                paper_id=cit.paper_id,
                number=int(cit.number),
                title=paper.title or "",
                authors=_parse_authors(paper.authors),
                year=year,
                arxiv_id=paper.arxiv_id,
                doi=paper.doi,
            )
        )
    return out


async def _to_detail(session: AsyncSession, doc: Document) -> DocumentOut:
    sections = await _load_sections(session, doc.id)
    citations = await _load_citations(session, doc.id)
    return DocumentOut(
        id=doc.id,
        workspace_id=doc.workspace_id,
        title=doc.title,
        sections=sections,
        citations=citations,
        created_at=doc.created_at.isoformat() if doc.created_at else None,
        updated_at=doc.updated_at.isoformat() if doc.updated_at else None,
    )


@router.get("", response_model=DocumentListResponse)
async def list_documents(
    workspace_id: str,
    session: AsyncSession = Depends(get_db),
) -> DocumentListResponse:
    rs = await session.execute(
        select(Document)
        .where(Document.workspace_id == workspace_id)
        .order_by(Document.updated_at.desc())
    )
    docs = list(rs.scalars().all())
    items: list[DocumentSummary] = []
    for d in docs:
        sec_count = await session.scalar(
            select(func.count(DocumentSection.id)).where(DocumentSection.doc_id == d.id)
        )
        cit_count = await session.scalar(
            select(func.count(DocumentCitation.id)).where(DocumentCitation.doc_id == d.id)
        )
        items.append(
            DocumentSummary(
                id=d.id,
                workspace_id=d.workspace_id,
                title=d.title,
                section_count=int(sec_count or 0),
                citation_count=int(cit_count or 0),
                updated_at=d.updated_at.isoformat() if d.updated_at else None,
            )
        )
    return DocumentListResponse(items=items, total=len(items))


@router.post("", response_model=DocumentOut, status_code=201)
async def create_document(
    body: DocumentCreateBody,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    ws = await session.get(Workspace, body.workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    doc = Document(
        id=str(uuid.uuid4()),
        workspace_id=body.workspace_id,
        title=(body.title or "未命名论文").strip(),
    )
    session.add(doc)
    await session.flush()
    if body.use_template:
        for idx, (kind, title) in enumerate(DEFAULT_SECTIONS):
            session.add(
                DocumentSection(
                    id=str(uuid.uuid4()),
                    doc_id=doc.id,
                    kind=kind,
                    title=title,
                    order_index=idx,
                    content="",
                )
            )
    else:
        # 空白起步：给一个 body section
        session.add(
            DocumentSection(
                id=str(uuid.uuid4()),
                doc_id=doc.id,
                kind="body",
                title="正文",
                order_index=0,
                content="",
            )
        )
    await session.commit()
    await session.refresh(doc)
    return await _to_detail(session, doc)


_MAX_UPLOAD_BYTES = 10_000_000  # 10MB；docx / pdf 比纯文本大不少
_SUPPORTED_EXTS = {"md", "markdown", "txt", "docx", "pdf", "html", "htm", "rtf"}


@router.post("/upload", response_model=DocumentOut, status_code=201)
async def upload_document(
    workspace_id: str = Form(...),
    title: str = Form(""),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    """从常见文档格式（Markdown / 纯文本 / Word / PDF / HTML / RTF）创建文档。"""
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(raw) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="文件过大（超过 10MB）")

    fname = (file.filename or "").lower()
    ext = fname.rsplit(".", 1)[-1] if "." in fname else ""
    if ext not in _SUPPORTED_EXTS:
        raise HTTPException(
            status_code=400,
            detail="无法识别这个文件，请换成常见的文档格式（Markdown / 纯文本 / Word / PDF / HTML / RTF）",
        )

    doc_title = (title or "").strip()
    if not doc_title:
        base = (file.filename or "未命名文档").rsplit(".", 1)[0]
        doc_title = base.strip() or "未命名文档"

    try:
        if ext in ("md", "markdown"):
            content = _markdown_to_html(_decode_text(raw))
        elif ext == "txt":
            content = _plaintext_to_html(_decode_text(raw))
        elif ext == "docx":
            content = _docx_to_html(raw)
        elif ext == "pdf":
            content = _pdf_to_html(raw)
        elif ext in ("html", "htm"):
            content = _sanitize_html(_decode_text(raw))
        elif ext == "rtf":
            content = _rtf_to_html(raw)
        else:
            raise RuntimeError("unreachable")
    except HTTPException:
        raise
    except Exception as e:  # pragma: no cover — 转换异常统一给友好提示
        raise HTTPException(
            status_code=400,
            detail=f"无法解析这个文件：{e}",
        )

    if not content.strip():
        raise HTTPException(status_code=400, detail="文件解析后内容为空")

    doc = Document(
        id=str(uuid.uuid4()),
        workspace_id=workspace_id,
        title=doc_title,
    )
    session.add(doc)
    await session.flush()
    session.add(
        DocumentSection(
            id=str(uuid.uuid4()),
            doc_id=doc.id,
            kind="body",
            title="正文",
            order_index=0,
            content=content,
        )
    )
    await session.commit()
    await session.refresh(doc)
    return await _to_detail(session, doc)


def _decode_text(raw: bytes) -> str:
    """尝试 UTF-8/UTF-8-BOM；失败再退 GBK；都失败抛 400。"""
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise HTTPException(status_code=400, detail="无法识别文件编码")


def _markdown_to_html(md: str) -> str:
    """Markdown → HTML，保留 [N] 字面（不会触发标号渲染）。"""
    try:
        from markdown_it import MarkdownIt
    except Exception:
        return _plaintext_to_html(md)
    parser = MarkdownIt("commonmark", {"breaks": True, "html": False, "linkify": True})
    parser.enable("table")
    parser.enable("strikethrough")
    return parser.render(md or "").strip()


def _plaintext_to_html(text: str) -> str:
    """纯文本 → 简单 HTML：空行分段，每段 <p>，行内 \\n 用 <br>。"""
    import html as _html

    paragraphs = [p.strip() for p in (text or "").split("\n\n")]
    parts: list[str] = []
    for para in paragraphs:
        if not para:
            continue
        escaped = _html.escape(para).replace("\n", "<br>")
        parts.append(f"<p>{escaped}</p>")
    return "\n".join(parts) if parts else "<p></p>"


def _docx_to_html(raw: bytes) -> str:
    """Word(.docx) → HTML：保留标题层级、加粗 / 斜体 / 列表。"""
    import io

    import mammoth

    result = mammoth.convert_to_html(io.BytesIO(raw))
    html = (result.value or "").strip()
    if not html:
        return "<p></p>"
    return html


def _pdf_to_html(raw: bytes) -> str:
    """PDF 文本抽取（按页 → 段落）。不保留视觉排版，但能拿到可编辑文本。"""
    import io

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    paragraphs: list[str] = []
    for page in reader.pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        for chunk in text.split("\n\n"):
            chunk = chunk.strip()
            if chunk:
                paragraphs.append(chunk)
    joined = "\n\n".join(paragraphs)
    return _plaintext_to_html(joined) if joined else "<p>（PDF 未抽取到文本）</p>"


def _rtf_to_html(raw: bytes) -> str:
    """RTF → 纯文本 → HTML 段落。"""
    from striprtf.striprtf import rtf_to_text

    text = rtf_to_text(_decode_text(raw))
    return _plaintext_to_html(text)


_HTML_DANGEROUS_TAGS = re.compile(
    r"<(script|style|iframe|object|embed|link|meta)\b[^>]*>.*?</\1>",
    flags=re.IGNORECASE | re.DOTALL,
)
_HTML_VOID_DANGEROUS = re.compile(
    r"<(script|style|iframe|object|embed|link|meta)\b[^>]*/?>",
    flags=re.IGNORECASE,
)
_HTML_EVENT_ATTRS = re.compile(
    r"\s+on[a-z]+\s*=\s*(?:'[^']*'|\"[^\"]*\"|[^\s>]+)",
    flags=re.IGNORECASE,
)
_HTML_JS_HREF = re.compile(
    r"href\s*=\s*(?:'\s*javascript:[^']*'|\"\s*javascript:[^\"]*\")",
    flags=re.IGNORECASE,
)


def _sanitize_html(html: str) -> str:
    """简单清洗：剔除 script / style / iframe 等危险标签和 on* 事件属性。
    TipTap 只渲染白名单标签，未识别的会被 ProseMirror schema 在前端再过一遍，多一层保险。
    """
    # 抽出 <body> 内容（如果是完整 HTML 文档）
    m = re.search(r"<body\b[^>]*>([\s\S]*?)</body>", html, flags=re.IGNORECASE)
    body = m.group(1) if m else html
    body = _HTML_DANGEROUS_TAGS.sub("", body)
    body = _HTML_VOID_DANGEROUS.sub("", body)
    body = _HTML_EVENT_ATTRS.sub("", body)
    body = _HTML_JS_HREF.sub("href=\"#\"", body)
    return body.strip()


@router.get("/{doc_id}", response_model=DocumentOut)
async def get_document(
    doc_id: str,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    doc = await session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    return await _to_detail(session, doc)


@router.patch("/{doc_id}", response_model=DocumentOut)
async def update_document(
    doc_id: str,
    body: DocumentUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    doc = await session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    if body.title is not None:
        t = body.title.strip()
        if not t:
            raise HTTPException(status_code=400, detail="title 不能为空")
        doc.title = t
    await session.commit()
    await session.refresh(doc)
    return await _to_detail(session, doc)


@router.delete("/{doc_id}", status_code=204)
async def delete_document(
    doc_id: str,
    session: AsyncSession = Depends(get_db),
) -> None:
    doc = await session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    await session.delete(doc)
    await session.commit()
    return None


@router.post("/{doc_id}/sections", response_model=DocumentOut, status_code=201)
async def create_section(
    doc_id: str,
    body: SectionCreateBody,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    doc = await session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    if body.order_index is None:
        max_idx = await session.scalar(
            select(func.max(DocumentSection.order_index)).where(
                DocumentSection.doc_id == doc_id
            )
        )
        order_index = int(max_idx or -1) + 1
    else:
        order_index = int(body.order_index)
    # section.content 走跟 upload 同一套 sanitize，剔除 <script>/<iframe>/on* 事件等
    # XSS payload，避免前端某天用 dangerouslySetInnerHTML 渲染时被命中。
    s = DocumentSection(
        id=str(uuid.uuid4()),
        doc_id=doc_id,
        kind=(body.kind or "custom").strip().lower() or "custom",
        title=(body.title or "").strip(),
        order_index=order_index,
        content=_sanitize_html(body.content or "") if body.content else "",
    )
    session.add(s)
    await session.commit()
    await session.refresh(doc)
    return await _to_detail(session, doc)


@router.patch("/{doc_id}/sections/{section_id}", response_model=DocumentOut)
async def update_section(
    doc_id: str,
    section_id: str,
    body: SectionUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    s = await session.get(DocumentSection, section_id)
    if s is None or s.doc_id != doc_id:
        raise HTTPException(status_code=404, detail="章节不存在")
    if body.title is not None:
        s.title = body.title.strip()
    if body.content is not None:
        s.content = _sanitize_html(body.content)
    if body.order_index is not None:
        s.order_index = int(body.order_index)
    await session.commit()
    doc = await session.get(Document, doc_id)
    assert doc is not None
    await session.refresh(doc)
    return await _to_detail(session, doc)


@router.delete("/{doc_id}/sections/{section_id}", response_model=DocumentOut)
async def delete_section(
    doc_id: str,
    section_id: str,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    s = await session.get(DocumentSection, section_id)
    if s is None or s.doc_id != doc_id:
        raise HTTPException(status_code=404, detail="章节不存在")
    await session.delete(s)
    await session.commit()
    doc = await session.get(Document, doc_id)
    assert doc is not None
    return await _to_detail(session, doc)


async def _renumber_citations(session: AsyncSession, doc_id: str) -> None:
    """按 created_at 顺序重排 1..N，保持稳定。"""
    rs = await session.execute(
        select(DocumentCitation)
        .where(DocumentCitation.doc_id == doc_id)
        .order_by(DocumentCitation.created_at.asc())
    )
    for i, c in enumerate(rs.scalars().all(), start=1):
        if c.number != i:
            c.number = i
    await session.flush()


@router.post("/{doc_id}/suggest-citations", response_model=SuggestCitationsResponse)
async def suggest_citations(
    doc_id: str,
    body: SuggestCitationsBody,
    session: AsyncSession = Depends(get_db),
) -> SuggestCitationsResponse:
    doc = await session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    text = (body.selection_text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="selection_text 不能为空")

    # 工作区论文优先（标注 in_workspace=True）
    from app.models.workspace import WorkspacePaper

    rs_ws = await session.execute(
        select(WorkspacePaper.paper_id).where(
            WorkspacePaper.workspace_id == doc.workspace_id
        )
    )
    ws_paper_ids: set[str] = {row[0] for row in rs_ws.all()}

    # 多召回（top_k * 3）+ 阈值过滤；rerank 分 < min_score 视为无关不返回。
    # 不加阈值的话用户会看到一堆 0.0002 这种 trash candidate，体验很差。
    chunks = await Retriever().retrieve(text, top_k=max(body.top_k * 3, body.top_k))
    seen: set[str] = set()
    cands: list[CitationCandidate] = []
    for c in chunks:
        score = float(c.get("score") or 0.0)
        if score < body.min_score:
            continue
        pid = str(c.get("paper_id") or "")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        paper = await session.get(Paper, pid)
        if paper is None:
            continue
        year = paper.created_at.year if paper.created_at else None
        cands.append(
            CitationCandidate(
                paper_id=pid,
                score=score,
                title=paper.title or "",
                authors=_parse_authors(paper.authors),
                year=year,
                arxiv_id=paper.arxiv_id,
                doi=paper.doi,
                matched_text=str(c.get("text") or "")[:240],
                in_workspace=pid in ws_paper_ids,
            )
        )
    # 工作区论文置前
    cands.sort(key=lambda x: (not x.in_workspace, -x.score))
    return SuggestCitationsResponse(candidates=cands[: body.top_k])


@router.post("/{doc_id}/citations", response_model=DocumentOut, status_code=201)
async def add_citation(
    doc_id: str,
    body: CitationAddBody,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    doc = await session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    paper = await session.get(Paper, body.paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="paper 不存在")
    # 已存在则复用编号
    rs = await session.execute(
        select(DocumentCitation).where(
            (DocumentCitation.doc_id == doc_id)
            & (DocumentCitation.paper_id == body.paper_id)
        )
    )
    existing = rs.scalar_one_or_none()
    if existing is None:
        max_num = await session.scalar(
            select(func.max(DocumentCitation.number)).where(
                DocumentCitation.doc_id == doc_id
            )
        )
        cit = DocumentCitation(
            id=str(uuid.uuid4()),
            doc_id=doc_id,
            paper_id=body.paper_id,
            number=int(max_num or 0) + 1,
        )
        session.add(cit)
        await session.commit()
    return await _to_detail(session, doc)


@router.delete("/{doc_id}/citations/{citation_id}", response_model=DocumentOut)
async def delete_citation(
    doc_id: str,
    citation_id: str,
    session: AsyncSession = Depends(get_db),
) -> DocumentOut:
    cit = await session.get(DocumentCitation, citation_id)
    if cit is None or cit.doc_id != doc_id:
        raise HTTPException(status_code=404, detail="引用不存在")
    await session.delete(cit)
    await session.flush()
    await _renumber_citations(session, doc_id)
    await session.commit()
    doc = await session.get(Document, doc_id)
    assert doc is not None
    return await _to_detail(session, doc)


_POLISH_PROMPT = (
    "你是中文学术写作编辑。请润色以下段落：保持原意与术语，提升流畅度、严谨度与可读性；"
    "不要扩写新信息；保留原始的 [N] 引用标号不变；只返回润色后的正文文本，不要解释。"
    "{instruction_block}\n\n原文：\n{original}\n\n润色后："
)


@router.post("/{doc_id}/polish", response_model=PolishResponse)
async def polish(
    doc_id: str,
    body: PolishBody,
    session: AsyncSession = Depends(get_db),
) -> PolishResponse:
    doc = await session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    text = (body.selection_text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="selection_text 不能为空")
    if not llm_is_ready(get_settings()):
        raise HTTPException(status_code=503, detail="LLM 未配置")
    instr = (body.instruction or "").strip()
    instruction_block = f"\n额外要求：{instr}\n" if instr else ""
    prompt = _POLISH_PROMPT.format(instruction_block=instruction_block, original=text)
    llm = get_llm_provider()
    result = await llm.chat([{"role": "user", "content": prompt}])
    polished = (result or "").strip()
    if not polished:
        raise HTTPException(status_code=502, detail="LLM 返回为空")
    return PolishResponse(original=text, polished=polished)
