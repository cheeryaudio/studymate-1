# Agent tool implementations grouped by domain.
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.agents.tool_runtime import AgentContext, ToolResult
from app.agents.tool_support import BACKEND_ROOT, _fire_and_forget
from app.api.papers import _run_preprocess_and_vectorize
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


_BACKEND_ROOT = BACKEND_ROOT


_ENV_PATH = _BACKEND_ROOT / ".env"


async def _apply_provider_env(
    updates: dict[str, str],
    *,
    probe: str,
) -> dict[str, Any]:
    """共享：调 safe_apply_env_updates 注入 reload/clear/probe 闭包。"""
    from app.config import reload_settings
    from app.providers.registry import (
        clear_provider_caches,
        get_embed_provider,
        get_llm_provider,
        get_rerank_provider,
    )
    from app.utils.env_file import safe_apply_env_updates

    async def _probe_llm() -> Any:
        return await get_llm_provider().chat([{"role": "user", "content": "hi"}])

    async def _probe_embed() -> Any:
        return await get_embed_provider().embed(["test"])

    async def _probe_rerank() -> Any:
        return await get_rerank_provider().rerank("q", ["a", "b"], top_n=2)

    probe_map = {
        "llm": _probe_llm,
        "embed": _probe_embed,
        "rerank": _probe_rerank,
    }
    pc = probe_map.get(probe)

    return await safe_apply_env_updates(
        _ENV_PATH,
        updates,
        probe=probe,  # type: ignore[arg-type]
        reload_settings=reload_settings,
        clear_provider_caches=clear_provider_caches,
        probe_callable=pc,
    )


async def _tool_switch_llm_provider(ctx: AgentContext, args: dict) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "改 LLM 会影响整个系统。请先告知用户改成什么 provider/model，得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    provider = str(args.get("provider") or "").strip().lower()
    model = str(args.get("model") or "").strip()
    api_key = str(args.get("api_key") or "").strip()
    base_url = str(args.get("base_url") or "").strip()
    conn_mode = str(args.get("connection_mode") or "official_api").strip()
    if conn_mode not in ("official_api", "custom_gateway"):
        return ToolResult(
            False,
            f"connection_mode 非法：{conn_mode}",
            {"error": "bad_connection_mode"},
        )
    if not provider or not model:
        return ToolResult(False, "缺少 provider 或 model。", {"error": "missing_args"})

    updates: dict[str, str] = {
        "LLM_PROVIDER": provider,
        "LLM_CONNECTION_MODE": conn_mode,
        "LLM_MODEL": model,
        "LLM_BASE_URL": base_url,
    }
    if api_key:
        updates["LLM_API_KEY"] = api_key

    res = await _apply_provider_env(updates, probe="llm")
    if not res["ok"]:
        return ToolResult(
            False,
            f"切换失败已回滚：{res['error']}",
            {
                "rolled_back": True,
                "backup_path": res.get("backup_path"),
                "error": res["error"],
            },
        )
    return ToolResult(
        True,
        f"LLM 已切换为 {provider} / {model}，自检通过。备份：{res.get('backup_path')}",
        {"provider": provider, "model": model, "backup_path": res.get("backup_path")},
    )


async def _tool_switch_embed_provider(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import func as _func
    from sqlalchemy import or_ as _or

    from app.config import get_settings as _gs
    from app.rag.collection_names import (
        chunks_collection_for,
        memory_collection_for,
    )

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "改 Embedding 会影响向量化与 RAG。请先告知用户改成什么 provider/model，得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    provider = str(args.get("provider") or "").strip().lower()
    model = str(args.get("model") or "").strip()
    api_key = str(args.get("api_key") or "").strip()
    base_url = str(args.get("base_url") or "").strip()
    conn_mode = str(args.get("connection_mode") or "official_api").strip()
    if conn_mode not in ("official_api", "custom_gateway"):
        return ToolResult(
            False,
            f"connection_mode 非法：{conn_mode}",
            {"error": "bad_connection_mode"},
        )
    if not provider or not model:
        return ToolResult(False, "缺少 provider 或 model。", {"error": "missing_args"})

    # 切换前预探：统计将变成"过期向量"的论文（embed_provider/model != 新值）
    prev = _gs()
    prev_provider = (prev.EMBED_PROVIDER or "").strip().lower() or None
    prev_model = (prev.EMBED_MODEL or "").strip() or None
    same_target = prev_provider == provider and prev_model == model

    rs = await ctx.session.execute(
        select(_func.count(Paper.id)).where(Paper.status == PaperStatus.vectorized)
    )
    total_vectorized = int(rs.scalar() or 0)
    rs2 = await ctx.session.execute(
        select(_func.count(Paper.id))
        .where(Paper.status == PaperStatus.vectorized)
        .where(
            _or(
                Paper.embed_provider == None,  # noqa: E711  legacy 行
                Paper.embed_provider != provider,
                Paper.embed_model != model,
            )
        )
    )
    will_be_stale = 0 if same_target else int(rs2.scalar() or 0)

    updates: dict[str, str] = {
        "EMBED_PROVIDER": provider,
        "EMBED_CONNECTION_MODE": conn_mode,
        "EMBED_MODEL": model,
        "EMBED_BASE_URL": base_url,
    }
    if api_key:
        updates["EMBED_API_KEY"] = api_key

    res = await _apply_provider_env(updates, probe="embed")
    if not res["ok"]:
        return ToolResult(
            False,
            f"切换失败已回滚：{res['error']}",
            {
                "rolled_back": True,
                "backup_path": res.get("backup_path"),
                "error": res["error"],
            },
        )

    new_chunks = chunks_collection_for(provider, model)
    new_memory = memory_collection_for(provider, model)
    summary = f"Embedding 已切换为 {provider} / {model}，自检通过。"
    summary += (
        f"\n新文献集合：{new_chunks}；新记忆集合：{new_memory}（首次写入时自动建）。"
    )
    if will_be_stale > 0:
        summary += (
            f"\n⚠ 库里 {will_be_stale} / {total_vectorized} 篇用旧 embed 模型向量化，"
            "在新模型下不会出现在 RAG 检索结果中，可对这些论文重新调 ingest_paper 重做向量化。"
        )
    elif total_vectorized > 0 and same_target:
        summary += (
            f"\n（目标 provider/model 未变，{total_vectorized} 篇向量仍直接可用。）"
        )
    summary += f"\n备份：{res.get('backup_path')}"

    return ToolResult(
        True,
        summary,
        {
            "provider": provider,
            "model": model,
            "new_chunks_collection": new_chunks,
            "new_memory_collection": new_memory,
            "prev_provider": prev_provider,
            "prev_model": prev_model,
            "will_be_stale": will_be_stale,
            "total_vectorized": total_vectorized,
            "backup_path": res.get("backup_path"),
        },
    )


async def _tool_update_rag_settings(ctx: AgentContext, args: dict) -> ToolResult:
    from app.rag.rag_settings import clamp_rag_top_k

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "更改 RAG 设置请先告知用户具体改动，得到确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    top_k_raw = args.get("top_k")
    use_rerank_raw = args.get("use_rerank")
    if top_k_raw is None and use_rerank_raw is None:
        return ToolResult(
            False, "请至少提供 top_k 或 use_rerank。", {"error": "no_change"}
        )

    updates: dict[str, str] = {}
    parts: list[str] = []
    if top_k_raw is not None:
        try:
            top_k = clamp_rag_top_k(int(top_k_raw))
        except (TypeError, ValueError):
            return ToolResult(
                False, f"top_k 非整数：{top_k_raw}", {"error": "bad_top_k"}
            )
        updates["RAG_TOP_K"] = str(top_k)
        parts.append(f"top_k={top_k}")
    if use_rerank_raw is not None:
        updates["RAG_USE_RERANK"] = "true" if bool(use_rerank_raw) else "false"
        parts.append(f"use_rerank={'true' if use_rerank_raw else 'false'}")

    res = await _apply_provider_env(updates, probe="none")
    if not res["ok"]:
        return ToolResult(
            False,
            f"RAG 设置写入失败已回滚：{res['error']}",
            {
                "rolled_back": True,
                "backup_path": res.get("backup_path"),
                "error": res["error"],
            },
        )
    return ToolResult(
        True,
        "RAG 设置已更新：" + "，".join(parts) + f"。备份：{res.get('backup_path')}",
        {"changed": updates, "backup_path": res.get("backup_path")},
    )


async def _tool_update_translation_provider(
    ctx: AgentContext, args: dict
) -> ToolResult:
    if not args.get("confirmed"):
        return ToolResult(
            False,
            "切换翻译引擎请先告知用户改成哪种，得到确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    provider = str(args.get("provider") or "").strip().lower()
    if provider not in ("google", "bing", "baidu", "libretranslate"):
        return ToolResult(
            False,
            "provider 须为 google | bing | baidu | libretranslate。",
            {"error": "bad_provider"},
        )

    updates: dict[str, str] = {
        "FREE_TRANSLATE_PROVIDER": provider,
        "FREE_TRANSLATE_BASE_URL": str(
            args.get("libretranslate_base_url") or ""
        ).strip()
        or "https://libretranslate.com",
    }
    if str(args.get("libretranslate_api_key") or "").strip():
        updates["FREE_TRANSLATE_API_KEY"] = str(args["libretranslate_api_key"]).strip()
    if str(args.get("baidu_app_id") or "").strip():
        updates["BAIDU_FANYI_APP_ID"] = str(args["baidu_app_id"]).strip()
    if str(args.get("baidu_secret_key") or "").strip():
        updates["BAIDU_FANYI_SECRET_KEY"] = str(args["baidu_secret_key"]).strip()

    res = await _apply_provider_env(updates, probe="none")
    if not res["ok"]:
        return ToolResult(
            False,
            f"切换失败已回滚：{res['error']}",
            {
                "rolled_back": True,
                "backup_path": res.get("backup_path"),
                "error": res["error"],
            },
        )
    return ToolResult(
        True,
        f"翻译引擎已切换为 {provider}。备份：{res.get('backup_path')}",
        {"provider": provider, "backup_path": res.get("backup_path")},
    )


async def _tool_run_system_self_check(ctx: AgentContext, args: dict) -> ToolResult:
    import time as _time

    from app.config import embed_is_ready, get_settings, llm_is_ready, reload_settings
    from app.providers.registry import (
        clear_provider_caches,
        get_embed_provider,
        get_llm_provider,
        get_rerank_provider,
    )

    kind = (str(args.get("provider_type") or "all").strip().lower()) or "all"
    if kind not in ("llm", "embed", "rerank", "all"):
        return ToolResult(False, f"provider_type 非法：{kind}", {"error": "bad_kind"})

    try:
        reload_settings()
        clear_provider_caches()
    except Exception:
        pass
    cfg = get_settings()

    async def _check_llm() -> dict[str, Any]:
        t0 = _time.perf_counter()
        if not llm_is_ready(cfg):
            return {
                "ok": False,
                "latency_ms": 0,
                "error": "LLM 未就绪（缺 Key 或 Base URL）",
            }
        try:
            await get_llm_provider().chat([{"role": "user", "content": "hi"}])
            return {"ok": True, "latency_ms": int((_time.perf_counter() - t0) * 1000)}
        except Exception as e:
            return {
                "ok": False,
                "latency_ms": int((_time.perf_counter() - t0) * 1000),
                "error": str(e),
            }

    async def _check_embed() -> dict[str, Any]:
        t0 = _time.perf_counter()
        if not embed_is_ready(cfg):
            return {"ok": False, "latency_ms": 0, "error": "Embedding 未就绪"}
        try:
            await get_embed_provider().embed(["test"])
            return {"ok": True, "latency_ms": int((_time.perf_counter() - t0) * 1000)}
        except Exception as e:
            return {
                "ok": False,
                "latency_ms": int((_time.perf_counter() - t0) * 1000),
                "error": str(e),
            }

    async def _check_rerank() -> dict[str, Any]:
        t0 = _time.perf_counter()
        try:
            rr = get_rerank_provider()
            await rr.rerank("q", ["a", "b"], top_n=2)
            return {"ok": True, "latency_ms": int((_time.perf_counter() - t0) * 1000)}
        except Exception as e:
            return {
                "ok": False,
                "latency_ms": int((_time.perf_counter() - t0) * 1000),
                "error": str(e),
            }

    results: dict[str, Any] = {}
    if kind in ("llm", "all"):
        results["llm"] = await _check_llm()
    if kind in ("embed", "all"):
        results["embed"] = await _check_embed()
    if kind in ("rerank", "all"):
        results["rerank"] = await _check_rerank()

    parts: list[str] = []
    all_ok = True
    for k, v in results.items():
        ok = bool(v.get("ok"))
        all_ok = all_ok and ok
        if ok:
            parts.append(f"{k} ✓ {v.get('latency_ms', 0)}ms")
        else:
            parts.append(f"{k} ✗ {v.get('error', '')}")
    summary = "自检：" + " | ".join(parts)
    return ToolResult(all_ok, summary, {"checks": results})


async def _tool_get_recent_errors(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import timedelta

    from app.models.agent_interaction import ChatAgentEvent

    try:
        window = max(1, min(int(args.get("window_minutes") or 60), 1440))
    except (TypeError, ValueError):
        window = 60
    try:
        limit = max(1, min(int(args.get("limit") or 20), 100))
    except (TypeError, ValueError):
        limit = 20
    since = datetime.now(UTC) - timedelta(minutes=window)

    # 失败任务
    task_stmt = (
        select(AgentTask)
        .where(AgentTask.status == TaskStatus.failed)
        .where(AgentTask.finished_at >= since)
        .order_by(AgentTask.finished_at.desc())
        .limit(limit)
    )
    rs = await ctx.session.execute(task_stmt)
    failed_tasks = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "related_paper_id": t.related_paper_id,
            "error_message": t.error_message,
            "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        }
        for t in rs.scalars().all()
    ]

    # 失败的 agent 事件
    evt_stmt = (
        select(ChatAgentEvent)
        .where(ChatAgentEvent.status == "failed")
        .where(ChatAgentEvent.created_at >= since)
        .order_by(ChatAgentEvent.created_at.desc())
        .limit(limit)
    )
    rs2 = await ctx.session.execute(evt_stmt)
    failed_events = [
        {
            "event_id": e.id,
            "conversation_id": e.conversation_id,
            "event_type": e.event_type.value,
            "title": e.title,
            "payload": e.payload or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in rs2.scalars().all()
    ]

    summary = f"最近 {window} 分钟：失败任务 {len(failed_tasks)} 条，失败事件 {len(failed_events)} 条。"
    if not failed_tasks and not failed_events:
        summary = f"最近 {window} 分钟内没有失败事件。"
    return ToolResult(
        True,
        summary,
        {
            "window_minutes": window,
            "failed_tasks": failed_tasks,
            "failed_events": failed_events,
        },
    )


async def _tool_get_agent_events(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.agent_interaction import ChatAgentEvent

    conv_id = (str(args.get("conversation_id") or "").strip()) or None
    try:
        limit = max(1, min(int(args.get("limit") or 20), 100))
    except (TypeError, ValueError):
        limit = 20
    status = (str(args.get("status") or "").strip()) or None

    stmt = (
        select(ChatAgentEvent).order_by(ChatAgentEvent.created_at.desc()).limit(limit)
    )
    if conv_id:
        stmt = stmt.where(ChatAgentEvent.conversation_id == conv_id)
    if status:
        stmt = stmt.where(ChatAgentEvent.status == status)
    rs = await ctx.session.execute(stmt)
    items = [
        {
            "event_id": e.id,
            "conversation_id": e.conversation_id,
            "event_type": e.event_type.value,
            "title": e.title,
            "status": e.status,
            "payload": e.payload or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in rs.scalars().all()
    ]
    return ToolResult(
        True,
        f"返回 {len(items)} 条 agent 事件"
        + (f"（conversation={conv_id}）" if conv_id else "")
        + (f"，status={status}" if status else "")
        + "。",
        {"events": items},
    )


async def _tool_check_pipeline_health(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import timedelta

    from sqlalchemy import func as _func

    try:
        stuck_minutes = max(1, min(int(args.get("stuck_minutes") or 30), 1440))
    except (TypeError, ValueError):
        stuck_minutes = 30
    stuck_since = datetime.now(UTC) - timedelta(minutes=stuck_minutes)

    # 任务按 status + type 聚合
    rs = await ctx.session.execute(
        select(
            AgentTask.task_type, AgentTask.status, _func.count(AgentTask.id)
        ).group_by(AgentTask.task_type, AgentTask.status)
    )
    by_type_status: dict[str, dict[str, int]] = {}
    totals = {"pending": 0, "running": 0, "success": 0, "failed": 0}
    for ttype, st, n in rs.all():
        ts_name = ttype.value if hasattr(ttype, "value") else str(ttype)
        st_name = st.value if hasattr(st, "value") else str(st)
        by_type_status.setdefault(ts_name, {})[st_name] = int(n)
        totals[st_name] = totals.get(st_name, 0) + int(n)

    # stuck = 运行中且 started_at 在阈值之前
    stuck_stmt = (
        select(AgentTask)
        .where(AgentTask.status == TaskStatus.running)
        .where(AgentTask.started_at != None)  # noqa: E711
        .where(AgentTask.started_at <= stuck_since)
        .order_by(AgentTask.started_at.asc())
        .limit(20)
    )
    rs2 = await ctx.session.execute(stuck_stmt)
    stuck = [
        {
            "task_id": t.id,
            "task_type": t.task_type.value,
            "related_paper_id": t.related_paper_id,
            "started_at": t.started_at.isoformat() if t.started_at else None,
        }
        for t in rs2.scalars().all()
    ]

    # paper 状态分布
    rs3 = await ctx.session.execute(
        select(Paper.status, _func.count(Paper.id)).group_by(Paper.status)
    )
    paper_status = {
        (st.value if hasattr(st, "value") else str(st)): int(n) for st, n in rs3.all()
    }

    # 用旧 embed 模型向量化的论文（与当前 EMBED_PROVIDER/MODEL 不符）
    from sqlalchemy import or_ as _or_

    from app.config import get_settings as _gs2

    cur = _gs2()
    cur_p = (cur.EMBED_PROVIDER or "").strip().lower() or None
    cur_m = (cur.EMBED_MODEL or "").strip() or None
    rs4 = await ctx.session.execute(
        select(_func.count(Paper.id))
        .where(Paper.status == PaperStatus.vectorized)
        .where(
            _or_(
                Paper.embed_provider == None,  # noqa: E711
                Paper.embed_provider != cur_p,
                Paper.embed_model != cur_m,
            )
        )
        if cur_p and cur_m
        else select(_func.count(Paper.id)).where(Paper.status == PaperStatus.vectorized)
    )
    stale_count = int(rs4.scalar() or 0) if (cur_p and cur_m) else 0

    summary = (
        f"任务：pending {totals.get('pending', 0)} / running {totals.get('running', 0)} "
        f"/ success {totals.get('success', 0)} / failed {totals.get('failed', 0)}；"
        f"疑似卡住（>{stuck_minutes}min）{len(stuck)} 条；"
        f"papers 状态：{paper_status}"
    )
    if cur_p and cur_m and stale_count > 0:
        summary += (
            f"；⚠ {stale_count} 篇用旧 embed 模型向量化"
            f"（当前是 {cur_p}/{cur_m}），不在新 RAG 检索结果里"
        )

    return ToolResult(
        True,
        summary,
        {
            "tasks_by_type_status": by_type_status,
            "task_totals": totals,
            "stuck_tasks": stuck,
            "stuck_threshold_minutes": stuck_minutes,
            "papers_by_status": paper_status,
            "current_embed": {"provider": cur_p, "model": cur_m},
            "stale_vectorized_papers": stale_count,
        },
    )


async def _tool_inspect_qdrant_collection(ctx: AgentContext, args: dict) -> ToolResult:
    from qdrant_client import AsyncQdrantClient

    from app.config import get_settings as _gs
    from app.rag.collection_names import (
        current_chunks_collection,
        current_memory_collection,
    )

    settings = _gs()
    requested = (str(args.get("collection") or "").strip()) or None
    chunks_base = settings.QDRANT_COLLECTION
    memory_base = settings.QDRANT_MEMORY_COLLECTION
    current_chunks = current_chunks_collection()
    current_memory = current_memory_collection()

    client = AsyncQdrantClient(url=settings.QDRANT_URL)
    try:
        try:
            cols = await client.get_collections()
            existing_names = [c.name for c in cols.collections]
        except Exception as e:
            return ToolResult(False, f"无法连接 Qdrant：{e}", {"error": str(e)})

        if requested:
            targets = [requested]
        else:
            # 列出所有 chunks_* / memory_* 形式的集合，加上 base / current 兜底
            targets_set = set()
            for n in existing_names:
                if n == chunks_base or n.startswith(chunks_base + "_"):
                    targets_set.add(n)
                if n == memory_base or n.startswith(memory_base + "_"):
                    targets_set.add(n)
            targets_set.update(
                {chunks_base, memory_base, current_chunks, current_memory}
            )
            targets = sorted(targets_set)

        info_out: list[dict[str, Any]] = []
        for name in targets:
            entry: dict[str, Any] = {
                "collection": name,
                "exists": name in existing_names,
                "is_current_chunks": name == current_chunks,
                "is_current_memory": name == current_memory,
            }
            if name in existing_names:
                try:
                    inf = await client.get_collection(collection_name=name)
                    cfg = inf.config
                    params = getattr(cfg, "params", None)
                    vec_cfg = getattr(params, "vectors", None) if params else None
                    dim = getattr(vec_cfg, "size", None) if vec_cfg else None
                    distance = getattr(vec_cfg, "distance", None) if vec_cfg else None
                    entry.update(
                        {
                            "vectors_count": getattr(inf, "vectors_count", None),
                            "points_count": getattr(inf, "points_count", None),
                            "indexed_count": getattr(
                                inf, "indexed_vectors_count", None
                            ),
                            "status": str(getattr(inf, "status", "")),
                            "dim": dim,
                            "distance": str(distance) if distance else None,
                        }
                    )
                except Exception as e:
                    entry["error"] = str(e)
            info_out.append(entry)
    finally:
        await client.close()

    parts = []
    for e in info_out:
        flag = ""
        if e.get("is_current_chunks"):
            flag = "★chunks"
        elif e.get("is_current_memory"):
            flag = "★memory"
        if not e["exists"]:
            parts.append(f"{e['collection']}=不存在{(' '+flag) if flag else ''}")
        else:
            parts.append(
                f"{e['collection']}={e.get('points_count', '?')}点/dim={e.get('dim', '?')}"
                f"{(' '+flag) if flag else ''}"
            )
    return ToolResult(
        True,
        "Qdrant：" + " | ".join(parts) if parts else "Qdrant 未发现相关集合",
        {
            "current_chunks": current_chunks,
            "current_memory": current_memory,
            "collections": info_out,
        },
    )


async def _tool_tail_backend_logs(ctx: AgentContext, args: dict) -> ToolResult:
    from app.utils.logger import get_log_file_path

    log_path = get_log_file_path()
    if log_path is None:
        return ToolResult(
            False,
            "未启用日志文件副本（setup_logging 阶段创建文件失败）。",
            {"error": "no_log_file"},
        )
    if not log_path.is_file():
        return ToolResult(
            True,
            f"日志文件还不存在（{log_path}）；最近无写入。",
            {"path": str(log_path), "lines": []},
        )

    try:
        lines_n = max(1, min(int(args.get("lines") or 100), 1000))
    except (TypeError, ValueError):
        lines_n = 100
    level = (str(args.get("level") or "").strip().upper()) or None
    grep = (str(args.get("grep") or "")).strip() or None

    try:
        # 简单实现：读尾部 ~ lines_n * 200 字节，再切行；避免读全文件
        approx_bytes = max(8192, lines_n * 200)
        with log_path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - approx_bytes))
            data = f.read()
        text = data.decode("utf-8", errors="replace")
        all_lines = text.splitlines()
        if level:
            all_lines = [ln for ln in all_lines if f" {level} " in ln]
        if grep:
            all_lines = [ln for ln in all_lines if grep in ln]
        tail = all_lines[-lines_n:]
    except Exception as e:
        return ToolResult(False, f"读取日志失败：{e}", {"error": str(e)})

    summary = f"日志末尾 {len(tail)} 行（共匹配 {len(all_lines)} 行）。"
    return ToolResult(
        True,
        summary,
        {
            "path": str(log_path),
            "filtered_total": len(all_lines),
            "returned": len(tail),
            "lines": tail,
        },
    )


async def _tool_revectorize_stale_papers(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import or_ as _or

    from app.config import get_settings as _gs
    from app.rag.collection_names import current_chunks_collection

    try:
        limit = max(1, min(int(args.get("limit") or 20), 200))
    except (TypeError, ValueError):
        limit = 20

    cfg = _gs()
    cur_p = (cfg.EMBED_PROVIDER or "").strip().lower() or None
    cur_m = (cfg.EMBED_MODEL or "").strip() or None
    cur_collection = current_chunks_collection()
    if not cur_p or not cur_m:
        return ToolResult(
            False,
            "当前 EMBED_PROVIDER / EMBED_MODEL 未配置，无法判定 stale。先在设置里配好 Embedding。",
            {"error": "embed_not_configured"},
        )

    stmt = (
        select(Paper)
        .where(Paper.status == PaperStatus.vectorized)
        .where(
            _or(
                Paper.embed_provider == None,  # noqa: E711
                Paper.embed_provider != cur_p,
                Paper.embed_model != cur_m,
                Paper.embed_collection == None,  # noqa: E711
                Paper.embed_collection != cur_collection,
            )
        )
        .order_by(Paper.updated_at.asc())
        .limit(limit)
    )
    rs = await ctx.session.execute(stmt)
    stale = list(rs.scalars().all())

    if not stale:
        return ToolResult(
            True,
            f"没有需要重做向量化的论文（当前 embed: {cur_p}/{cur_m}）。",
            {"queued": 0, "current_embed": {"provider": cur_p, "model": cur_m}},
        )

    items_preview = [
        {
            "paper_id": p.id,
            "title": (p.title or "")[:80],
            "old_embed_provider": p.embed_provider,
            "old_embed_model": p.embed_model,
        }
        for p in stale
    ]

    if not args.get("confirmed"):
        return ToolResult(
            True,
            f"[干跑] 命中 {len(stale)} 篇 stale 论文（limit={limit}）。"
            f"传 confirmed=true 才会真正排队预处理+向量化（会消耗 LLM/embed tokens）。",
            {
                "dry_run": True,
                "would_queue": len(stale),
                "current_embed": {"provider": cur_p, "model": cur_m},
                "papers": items_preview,
            },
        )

    queued: list[str] = [p.id for p in stale]

    # 旧实现是 `for p in stale: _fire_and_forget(...)`——命中几十篇就同时起几十条
    # preprocess+vectorize 流水线，全砸向 embedding/LLM API 导致限流拒绝。改为起
    # 单个后台 worker，用信号量把同时在跑的流水线数卡在 EMBED_MAX_CONCURRENCY。
    # （embed() 内部还有一道全局并发闸；这里再限制流水线数，连 LLM 预处理一起兜住。）
    pipeline_concurrency = max(1, int(getattr(cfg, "EMBED_MAX_CONCURRENCY", 3) or 3))

    async def _bounded_revectorize(paper_ids: list[str], concurrency: int) -> None:
        sem = asyncio.Semaphore(concurrency)

        async def _one(pid: str) -> None:
            async with sem:
                try:
                    await _run_preprocess_and_vectorize(pid)
                except Exception as e:
                    logger.warning(
                        "[revectorize_stale] paper_id=%s 预处理+向量化失败: %s", pid, e
                    )

        await asyncio.gather(*[_one(pid) for pid in paper_ids], return_exceptions=True)

    _fire_and_forget(
        _bounded_revectorize(queued, pipeline_concurrency),
        label="revectorize_stale_bounded",
    )

    return ToolResult(
        True,
        f"已为 {len(queued)} 篇 stale 论文排队预处理+向量化（embed 切换到 {cur_p}/{cur_m}）。"
        "进度可在「任务动态」或 list_tasks 看。",
        {
            "queued": len(queued),
            "paper_ids": queued,
            "current_embed": {"provider": cur_p, "model": cur_m},
            "papers": items_preview,
        },
    )


async def _tool_cleanup_orphan_collections(ctx: AgentContext, args: dict) -> ToolResult:
    from qdrant_client import AsyncQdrantClient

    from app.config import get_settings as _gs
    from app.rag.collection_names import (
        chunks_collection_for,
        current_chunks_collection,
        current_memory_collection,
    )

    kind = (str(args.get("kind") or "all").strip().lower()) or "all"
    if kind not in ("all", "chunks", "memory"):
        return ToolResult(
            False, f"kind 非法：{kind}（all | chunks | memory）", {"error": "bad_kind"}
        )

    cfg = _gs()
    chunks_base = cfg.QDRANT_COLLECTION
    memory_base = cfg.QDRANT_MEMORY_COLLECTION
    current_chunks = current_chunks_collection()
    current_memory = current_memory_collection()

    # 新数据直接使用实际写入的 collection；旧行才按 provider/model 回推。
    rs = await ctx.session.execute(
        select(Paper.embed_collection, Paper.embed_provider, Paper.embed_model)
        .where(Paper.status == PaperStatus.vectorized)
        .distinct()
    )
    referenced_chunks: set[str] = {current_chunks}
    for exact_collection, prov, mdl in rs.all():
        if exact_collection:
            referenced_chunks.add(exact_collection)
        elif prov and mdl:
            referenced_chunks.add(chunks_collection_for(prov, mdl))
        else:
            # legacy 行（没记录 embed）默认指向 base 名（vector_store 老行为）
            referenced_chunks.add(chunks_base)

    client = AsyncQdrantClient(url=cfg.QDRANT_URL)
    try:
        try:
            cols = await client.get_collections()
        except Exception as e:
            return ToolResult(False, f"无法连接 Qdrant：{e}", {"error": str(e)})
        all_names = [c.name for c in cols.collections]

        chunks_orphans: list[str] = []
        memory_orphans: list[str] = []
        for name in all_names:
            is_chunk = (name == chunks_base) or name.startswith(chunks_base + "_")
            is_mem = (name == memory_base) or name.startswith(memory_base + "_")
            if is_chunk and name not in referenced_chunks:
                chunks_orphans.append(name)
            elif is_mem and name != current_memory:
                memory_orphans.append(name)

        targets: list[str] = []
        if kind in ("all", "chunks"):
            targets.extend(chunks_orphans)
        if kind in ("all", "memory"):
            targets.extend(memory_orphans)

        if not targets:
            return ToolResult(
                True,
                "没有孤儿集合可清理。",
                {
                    "referenced_chunks": sorted(referenced_chunks),
                    "current_chunks": current_chunks,
                    "current_memory": current_memory,
                    "chunks_orphans": [],
                    "memory_orphans": [],
                },
            )

        # 查每个候选集合的点数，info 里带上让用户能判断风险
        details: list[dict[str, Any]] = []
        for name in targets:
            entry: dict[str, Any] = {"collection": name, "points": None}
            try:
                inf = await client.get_collection(collection_name=name)
                entry["points"] = getattr(inf, "points_count", None)
            except Exception as e:
                entry["error"] = str(e)
            details.append(entry)

        if not args.get("confirmed"):
            return ToolResult(
                True,
                f"[干跑] 将删除 {len(targets)} 个孤儿集合（kind={kind}）。"
                "传 confirmed=true 才会真删（不可恢复）。",
                {
                    "dry_run": True,
                    "would_delete": targets,
                    "details": details,
                    "current_chunks": current_chunks,
                    "current_memory": current_memory,
                    "referenced_chunks": sorted(referenced_chunks),
                },
            )

        deleted: list[str] = []
        errors: list[dict[str, str]] = []
        for name in targets:
            try:
                await client.delete_collection(collection_name=name)
                deleted.append(name)
            except Exception as e:
                errors.append({"collection": name, "error": str(e)})

        return ToolResult(
            len(errors) == 0,
            f"已删除 {len(deleted)} 个孤儿集合"
            + (f"，{len(errors)} 个失败" if errors else "")
            + "。",
            {
                "deleted": deleted,
                "errors": errors,
                "details": details,
                "current_chunks": current_chunks,
                "current_memory": current_memory,
            },
        )
    finally:
        await client.close()


async def _tool_get_current_time(ctx: AgentContext, args: dict) -> ToolResult:
    from datetime import datetime as _dt

    now_utc = _dt.now(UTC)
    return ToolResult(
        True,
        f"当前 UTC 时间：{now_utc.isoformat(timespec='seconds')}",
        {
            "utc_iso": now_utc.isoformat(),
            "utc_unix": now_utc.timestamp(),
            "weekday": now_utc.strftime("%A"),
            "date": now_utc.strftime("%Y-%m-%d"),
        },
    )


async def _tool_read_current_config(ctx: AgentContext, args: dict) -> ToolResult:
    from app.config import (
        display_embed_api_base,
        display_llm_api_base,
        embed_is_ready,
        get_settings,
        llm_is_ready,
    )

    s = get_settings()

    def _mask(v: str | None) -> str:
        if not v:
            return ""
        v = str(v)
        if len(v) <= 6:
            return "***"
        return v[:4] + "***" + v[-2:]

    cfg = {
        "app_env": s.APP_ENV,
        "llm": {
            "provider": s.LLM_PROVIDER,
            "model": s.LLM_MODEL,
            "connection_mode": s.LLM_CONNECTION_MODE,
            "base_url": s.LLM_BASE_URL or display_llm_api_base(s),
            "api_key_masked": _mask(s.LLM_API_KEY),
            "ready": llm_is_ready(s),
        },
        "embed": {
            "provider": s.EMBED_PROVIDER,
            "model": s.EMBED_MODEL,
            "connection_mode": s.EMBED_CONNECTION_MODE,
            "base_url": s.EMBED_BASE_URL or display_embed_api_base(s),
            "api_key_masked": _mask(s.EMBED_API_KEY),
            "ready": embed_is_ready(s),
        },
        "rerank": {
            "provider": s.RERANK_PROVIDER,
            "model": s.RERANK_MODEL,
            "base_url": s.RERANK_BASE_URL,
            "api_key_masked": _mask(s.RERANK_API_KEY),
            "rag_use_rerank": bool(s.RAG_USE_RERANK),
        },
        "rag": {
            "top_k": s.RAG_TOP_K,
            "use_rerank": bool(s.RAG_USE_RERANK),
        },
        "translation": {
            "provider": s.FREE_TRANSLATE_PROVIDER,
            "libretranslate_base_url": s.FREE_TRANSLATE_BASE_URL,
        },
        "qdrant": {
            "url": s.QDRANT_URL,
            "chunks_collection_base": s.QDRANT_COLLECTION,
            "memory_collection_base": s.QDRANT_MEMORY_COLLECTION,
        },
        "agent": {
            "max_steps": s.CHAT_AGENT_MAX_STEPS,
            "max_steps_deep": s.CHAT_AGENT_MAX_STEPS_DEEP,
            "use_skills": s.CHAT_USE_SKILLS,
            "skill_playbook": s.CHAT_SKILL_PLAYBOOK,
            "use_agent_loop": s.CHAT_USE_AGENT_LOOP,
            "search_relevance_gate": s.CHAT_SEARCH_RELEVANCE_GATE,
            "search_relevance_threshold": s.CHAT_SEARCH_RELEVANCE_THRESHOLD,
        },
        "web_search": {
            "provider": s.WEB_SEARCH_PROVIDER,
            "searxng_url_set": bool(s.SEARXNG_URL),
        },
    }
    summary = (
        f"LLM: {cfg['llm']['provider']}/{cfg['llm']['model']}"
        + ("（就绪）" if cfg["llm"]["ready"] else "（未就绪）")
        + f" | Embed: {cfg['embed']['provider']}/{cfg['embed']['model']}"
        + ("（就绪）" if cfg["embed"]["ready"] else "（未就绪）")
        + f" | Rerank: {cfg['rerank']['provider']}"
        + f" | RAG top_k={cfg['rag']['top_k']} rerank={'on' if cfg['rag']['use_rerank'] else 'off'}"
    )
    return ToolResult(True, summary, {"config": cfg})


HANDLERS: dict[str, Any] = {
    "get_current_time": _tool_get_current_time,
    "read_current_config": _tool_read_current_config,
    "switch_llm_provider": _tool_switch_llm_provider,
    "switch_embed_provider": _tool_switch_embed_provider,
    "update_rag_settings": _tool_update_rag_settings,
    "update_translation_provider": _tool_update_translation_provider,
    "run_system_self_check": _tool_run_system_self_check,
    "get_recent_errors": _tool_get_recent_errors,
    "get_agent_events": _tool_get_agent_events,
    "check_pipeline_health": _tool_check_pipeline_health,
    "inspect_qdrant_collection": _tool_inspect_qdrant_collection,
    "tail_backend_logs": _tool_tail_backend_logs,
    "revectorize_stale_papers": _tool_revectorize_stale_papers,
    "cleanup_orphan_collections": _tool_cleanup_orphan_collections,
}
