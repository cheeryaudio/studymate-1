# Agent tool implementations grouped by domain.
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.agents.tool_runtime import AgentContext, ToolResult
from app.models.paper import Paper
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


async def _tool_translate_selection(ctx: AgentContext, args: dict) -> ToolResult:
    from app.providers.base import ProviderError
    from app.providers.translation import translate_text
    from app.utils.pdf_text import strip_urls_emails

    raw = str(args.get("text") or "")
    src = strip_urls_emails(raw).strip()
    if not src:
        return ToolResult(False, "翻译文本为空。", {"error": "empty_text"})
    target = (args.get("target_lang") or "zh").strip() or "zh"
    source = (args.get("source_lang") or "auto").strip() or "auto"
    mode = (args.get("mode") or "free").strip() or "free"
    try:
        translated = await translate_text(
            src, mode=mode, source_lang=source, target_lang=target
        )
    except ProviderError as e:
        return ToolResult(False, f"翻译失败（provider）：{e}", {"error": str(e)})
    except Exception as e:
        return ToolResult(False, f"翻译失败：{e}", {"error": str(e)})
    return ToolResult(
        True,
        f"已译({source}→{target}, mode={mode}, {len(translated)}字符)。",
        {
            "source_text": src,
            "translated_text": translated,
            "source_lang": source,
            "target_lang": target,
            "mode": mode,
        },
    )


async def _tool_translate_full_paper(ctx: AgentContext, args: dict) -> ToolResult:

    from app.api.translate import (
        _ensure_text,
        _get_or_create_translation,
        _read_translation,
        _translation_out,
    )
    from app.models.paper_translation import (
        PaperTranslationMode,
        PaperTranslationStatus,
    )
    from app.providers.base import ProviderError
    from app.providers.translation import translate_text
    from app.utils.pdf_text import (
        paper_body_path,
        translation_chunks,
        translation_path,
    )

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    paper = await ctx.session.get(Paper, pid)
    if paper is None:
        return ToolResult(False, f"文献不存在：{pid}", {"paper_id": pid})

    target = (args.get("target_lang") or "zh").strip() or "zh"
    source = (args.get("source_lang") or "auto").strip() or "auto"
    mode = (args.get("mode") or "free").strip() or "free"
    force = bool(args.get("force"))

    row = await _get_or_create_translation(ctx.session, paper.id, target)
    if (
        _read_translation(row.translation_path)
        and row.status == PaperTranslationStatus.done
        and not force
    ):
        out = _translation_out(row)
        return ToolResult(
            True,
            f"已复用缓存翻译（{out.char_count or 0} 字符）。",
            {"paper_id": pid, "status": out.status, "char_count": out.char_count},
        )

    try:
        extracted = _ensure_text(paper)
    except Exception as e:
        detail = getattr(e, "detail", None) or str(e)
        return ToolResult(False, f"无法抽取正文：{detail}", {"paper_id": pid})

    row.source_lang = source
    row.target_lang = target
    row.mode = PaperTranslationMode(mode)
    row.status = PaperTranslationStatus.running
    row.body_text_path = str(paper_body_path(paper.id).resolve())
    row.error_message = None
    row.updated_at = datetime.now(UTC)
    await ctx.session.commit()

    try:
        parts: list[str] = []
        for chunk in translation_chunks(extracted.content):
            parts.append(
                await translate_text(
                    chunk, mode=mode, source_lang=source, target_lang=target
                )
            )
        translated = "\n\n".join(parts).strip()
        out_path = translation_path(paper.id, target)
        out_path.write_text(translated, encoding="utf-8")
        row.translation_path = str(out_path.resolve())
        row.char_count = len(translated)
        row.status = PaperTranslationStatus.done
        row.error_message = None
        row.updated_at = datetime.now(UTC)
        await ctx.session.commit()
        return ToolResult(
            True,
            f"翻译完成（{len(translated)} 字符，保存至落库）。",
            {
                "paper_id": pid,
                "target_lang": target,
                "char_count": len(translated),
                "status": "done",
            },
        )
    except ProviderError as e:
        row.status = PaperTranslationStatus.failed
        row.error_message = str(e)
        row.updated_at = datetime.now(UTC)
        await ctx.session.commit()
        return ToolResult(False, f"翻译失败（provider）：{e}", {"paper_id": pid})
    except Exception as e:
        row.status = PaperTranslationStatus.failed
        row.error_message = str(e)
        row.updated_at = datetime.now(UTC)
        await ctx.session.commit()
        return ToolResult(False, f"翻译失败：{e}", {"paper_id": pid})


HANDLERS: dict[str, Any] = {
    "translate_selection": _tool_translate_selection,
    "translate_full_paper": _tool_translate_full_paper,
}
