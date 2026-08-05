# Agent tool implementations grouped by domain.
from __future__ import annotations

from typing import Any

from app.agents.tool_runtime import AgentContext, ToolResult
from app.models.paper import Paper
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


async def _tool_fetch_url(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.web_fetch import fetch_url

    url = str(args.get("url") or "").strip()
    if not url:
        return ToolResult(False, "缺少 url。", {"error": "missing_url"})
    extract = (str(args.get("extract") or "auto").strip().lower()) or "auto"
    if extract not in ("auto", "text", "html"):
        return ToolResult(False, f"extract 非法：{extract}", {"error": "bad_extract"})
    max_chars = args.get("max_chars")
    try:
        max_chars_int = int(max_chars) if max_chars is not None else None
    except (TypeError, ValueError):
        return ToolResult(
            False, f"max_chars 非整数：{max_chars}", {"error": "bad_max_chars"}
        )

    try:
        out = await fetch_url(url, max_chars=max_chars_int, extract=extract)
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})
    except Exception as e:
        return ToolResult(False, f"抓取失败：{e}", {"error": str(e)})

    summary = (
        f"{out['status_code']} {out.get('content_type','')} "
        f"{out['total_chars']} 字符"
        + ("（截断）" if out.get("chars_truncated") else "")
        + f"，方法 {out['extraction_method']}"
    )
    return ToolResult(True, summary, out)


async def _tool_workspace_list(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import list_files

    path = str(args.get("path") or "").strip()
    try:
        items = list_files(ctx.conversation_id, path)
    except (ValueError, FileNotFoundError) as e:
        return ToolResult(False, str(e), {"error": str(e)})

    out = [
        {
            "path": it.path,
            "size": it.size,
            "is_dir": it.is_dir,
            "modified_at": it.modified_at,
        }
        for it in items
    ]
    summary = f"工作区 {path or '/'} 下 {len(out)} 个条目。"
    return ToolResult(True, summary, {"path": path, "items": out})


async def _tool_workspace_read(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import read_file

    path = str(args.get("path") or "").strip()
    if not path:
        return ToolResult(False, "缺少 path。", {"error": "missing_path"})
    try:
        max_chars = max(200, min(int(args.get("max_chars") or 50_000), 200_000))
    except (TypeError, ValueError):
        max_chars = 50_000

    try:
        out = read_file(ctx.conversation_id, path, max_chars=max_chars)
    except FileNotFoundError as e:
        return ToolResult(False, str(e), {"error": "not_found", "path": path})
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})

    if not out.get("is_text"):
        return ToolResult(
            True,
            f"{path}: 二进制文件，{out['total_bytes']} 字节（不返回内容）。",
            out,
        )
    truncated = " (已截断)" if out.get("truncated") else ""
    return ToolResult(
        True,
        f"{path}: {out.get('total_chars', 0)} 字符{truncated}",
        out,
    )


async def _tool_workspace_write(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import write_file

    path = str(args.get("path") or "").strip()
    if not path:
        return ToolResult(False, "缺少 path。", {"error": "missing_path"})
    content = args.get("content")
    if content is None:
        return ToolResult(False, "缺少 content。", {"error": "missing_content"})
    if not isinstance(content, str):
        content = str(content)
    append = bool(args.get("append"))

    try:
        out = write_file(ctx.conversation_id, path, content, append=append)
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})

    verb = "追加到" if append else "写入"
    return ToolResult(
        True,
        f"已{verb} workspace 文件 {out['path']}（{out['size']} 字节）。",
        out,
    )


async def _tool_workspace_delete(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.workspace import delete_path

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除 workspace 文件不可恢复。请先告知用户具体路径，得到确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    path = str(args.get("path") or "").strip()
    if not path:
        return ToolResult(False, "缺少 path。", {"error": "missing_path"})
    try:
        out = delete_path(ctx.conversation_id, path)
    except ValueError as e:
        return ToolResult(False, str(e), {"error": str(e)})

    if not out.get("deleted"):
        return ToolResult(False, f"未删除（{out.get('reason')}）：{path}", out)
    return ToolResult(True, f"已删除 {out.get('kind')}：{path}", out)


async def _tool_web_search(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.web_search import web_search

    query = str(args.get("query") or "").strip()
    if not query:
        return ToolResult(False, "query 不能为空。", {"error": "empty_query"})
    backend_arg = (str(args.get("backend") or "auto").strip().lower()) or "auto"
    if backend_arg not in ("auto", "searxng", "ddg"):
        return ToolResult(
            False, f"backend 非法：{backend_arg}", {"error": "bad_backend"}
        )
    try:
        max_results = max(1, min(int(args.get("max_results") or 8), 30))
    except (TypeError, ValueError):
        max_results = 8

    try:
        res = await web_search(query, max_results=max_results, backend=backend_arg)  # type: ignore[arg-type]
    except Exception as e:
        return ToolResult(False, f"web 搜索失败：{e}", {"error": str(e)})

    if not res.hits:
        msg = f"web 搜索未命中（backend={res.backend}）。"
        if res.error:
            msg += f" 错误：{res.error}"
        return ToolResult(
            False,
            msg,
            {"query": query, "backend": res.backend, "error": res.error, "hits": []},
        )

    hits = [
        {"title": h.title, "url": h.url, "snippet": h.snippet[:300], "source": h.source}
        for h in res.hits
    ]
    note = f"（用 {res.backend}）"
    if res.error:
        note += f"；首选失败 fallback：{res.error}"
    return ToolResult(
        True,
        f"web 搜索「{query}」命中 {len(hits)} 条{note}。",
        {"query": query, "backend": res.backend, "hits": hits, "error": res.error},
    )


async def _tool_read_document(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import select as _sel

    from app.models.document import Document, DocumentCitation, DocumentSection

    doc_id = str(args.get("doc_id") or "").strip()
    if not doc_id:
        return ToolResult(False, "缺少 doc_id")
    doc = await ctx.session.get(Document, doc_id)
    if doc is None:
        return ToolResult(False, f"文档 {doc_id} 不存在")
    rs = await ctx.session.execute(
        _sel(DocumentSection)
        .where(DocumentSection.doc_id == doc_id)
        .order_by(DocumentSection.order_index.asc(), DocumentSection.created_at.asc())
    )
    sections = [
        {
            "id": s.id,
            "kind": s.kind,
            "title": s.title,
            "order_index": int(s.order_index or 0),
            "content": s.content or "",
        }
        for s in rs.scalars().all()
    ]
    rs2 = await ctx.session.execute(
        _sel(DocumentCitation)
        .where(DocumentCitation.doc_id == doc_id)
        .order_by(DocumentCitation.number.asc())
    )
    citations = [
        {"id": c.id, "paper_id": c.paper_id, "number": int(c.number)}
        for c in rs2.scalars().all()
    ]
    return ToolResult(
        True,
        f"已读取文档《{doc.title}》：{len(sections)} 节，{len(citations)} 条引用。",
        {
            "doc_id": doc.id,
            "title": doc.title,
            "workspace_id": doc.workspace_id,
            "sections": sections,
            "citations": citations,
        },
    )


async def _tool_update_document_section(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.document import Document, DocumentSection

    doc_id = str(args.get("doc_id") or "").strip()
    sec_id = str(args.get("section_id") or "").strip()
    content = args.get("content")
    if not doc_id or not sec_id:
        return ToolResult(False, "缺少 doc_id / section_id")
    if content is None:
        return ToolResult(False, "缺少 content")
    if not isinstance(content, str):
        content = str(content)
    if len(content) > 200_000:
        return ToolResult(False, "content 过长（>200KB），请分多次写或截短")
    sec = await ctx.session.get(DocumentSection, sec_id)
    if sec is None or sec.doc_id != doc_id:
        return ToolResult(False, "章节不存在")
    old_len = len(sec.content or "")
    sec.content = content
    await ctx.session.commit()
    doc = await ctx.session.get(Document, doc_id)
    return ToolResult(
        True,
        f"已覆盖文档《{doc.title if doc else doc_id}》的"
        f"「{sec.title or sec.kind}」章节（{old_len} → {len(content)} 字符）。",
        {
            "doc_id": doc_id,
            "section_id": sec_id,
            "old_length": old_len,
            "new_length": len(content),
        },
    )


async def _tool_append_document_section(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.document import Document, DocumentSection

    doc_id = str(args.get("doc_id") or "").strip()
    sec_id = str(args.get("section_id") or "").strip()
    text = args.get("text")
    if not doc_id or not sec_id:
        return ToolResult(False, "缺少 doc_id / section_id")
    if not text or not str(text).strip():
        return ToolResult(False, "text 为空")
    text = str(text)
    sec = await ctx.session.get(DocumentSection, sec_id)
    if sec is None or sec.doc_id != doc_id:
        return ToolResult(False, "章节不存在")
    existing = (sec.content or "").rstrip()
    sec.content = (existing + "\n\n" + text.strip()) if existing else text.strip()
    await ctx.session.commit()
    doc = await ctx.session.get(Document, doc_id)
    return ToolResult(
        True,
        f"已向《{doc.title if doc else doc_id}》的"
        f"「{sec.title or sec.kind}」章节追加 {len(text)} 字符。",
        {"doc_id": doc_id, "section_id": sec_id, "appended_chars": len(text)},
    )


async def _tool_add_document_citation(ctx: AgentContext, args: dict) -> ToolResult:
    import uuid as _uuid

    from sqlalchemy import func as _func
    from sqlalchemy import select as _sel

    from app.models.document import Document, DocumentCitation

    doc_id = str(args.get("doc_id") or "").strip()
    paper_id = str(args.get("paper_id") or "").strip()
    if not doc_id or not paper_id:
        return ToolResult(False, "缺少 doc_id / paper_id")
    doc = await ctx.session.get(Document, doc_id)
    if doc is None:
        return ToolResult(False, "文档不存在")
    paper = await ctx.session.get(Paper, paper_id)
    if paper is None:
        return ToolResult(False, "paper 不存在")
    # 已有则复用
    rs = await ctx.session.execute(
        _sel(DocumentCitation).where(
            (DocumentCitation.doc_id == doc_id)
            & (DocumentCitation.paper_id == paper_id)
        )
    )
    existing = rs.scalar_one_or_none()
    if existing is not None:
        return ToolResult(
            True,
            f"《{paper.title or paper_id}》已是文档第 [{existing.number}] 条引用，复用即可。",
            {
                "doc_id": doc_id,
                "paper_id": paper_id,
                "number": int(existing.number),
                "reused": True,
                "marker": f"[{existing.number}]",
            },
        )
    max_num = await ctx.session.scalar(
        _sel(_func.max(DocumentCitation.number)).where(
            DocumentCitation.doc_id == doc_id
        )
    )
    number = int(max_num or 0) + 1
    cit = DocumentCitation(
        id=str(_uuid.uuid4()),
        doc_id=doc_id,
        paper_id=paper_id,
        number=number,
    )
    ctx.session.add(cit)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已把《{paper.title or paper_id}》加为第 [{number}] 条引用。"
        "现在可以 update_document_section / append_to_document_section 在正文里插 [{number}]。",
        {
            "doc_id": doc_id,
            "paper_id": paper_id,
            "number": number,
            "reused": False,
            "marker": f"[{number}]",
            "paper_title": paper.title,
        },
    )


HANDLERS: dict[str, Any] = {
    "read_document": _tool_read_document,
    "update_document_section": _tool_update_document_section,
    "append_to_document_section": _tool_append_document_section,
    "add_document_citation": _tool_add_document_citation,
    "web_search": _tool_web_search,
    "fetch_url": _tool_fetch_url,
    "workspace_list": _tool_workspace_list,
    "workspace_read": _tool_workspace_read,
    "workspace_write": _tool_workspace_write,
    "workspace_delete": _tool_workspace_delete,
}
