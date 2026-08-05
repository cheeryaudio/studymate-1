# Agent tool implementations grouped by domain.
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.agents.tool_runtime import AgentContext, ToolResult
from app.models.paper import Paper
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


async def _tool_list_topics(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import func as _func

    from app.models.topic import PaperTopic, Topic

    is_auto = args.get("is_auto")
    stmt = select(Topic).order_by(Topic.is_auto.asc(), Topic.name.asc())
    if isinstance(is_auto, bool):
        stmt = stmt.where(Topic.is_auto == is_auto)
    rs = await ctx.session.execute(stmt)
    topics = list(rs.scalars().all())
    items: list[dict[str, Any]] = []
    for t in topics:
        cnt_rs = await ctx.session.execute(
            select(_func.count(PaperTopic.paper_id)).where(PaperTopic.topic_id == t.id)
        )
        items.append(
            {
                "topic_id": t.id,
                "name": t.name,
                "slug": t.slug,
                "description": t.description or "",
                "is_auto": bool(t.is_auto),
                "paper_count": int(cnt_rs.scalar() or 0),
            }
        )
    note = (
        "（库内还没有任何 topic，可考虑 create_topic 建几个或 auto_classify_paper 让 agent 自动建）"
        if not items
        else ""
    )
    return ToolResult(True, f"共 {len(items)} 个主题。{note}", {"topics": items})


async def _tool_create_topic(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.topic import Topic
    from app.services.topics import color_or_default, slugify

    name = str(args.get("name") or "").strip()
    if not name:
        return ToolResult(False, "name 不能为空。", {"error": "empty_name"})
    if len(name) > 80:
        return ToolResult(False, "name 不超过 80 字符。", {"error": "name_too_long"})

    slug = slugify(name)
    dup = await ctx.session.execute(
        select(Topic).where((Topic.name == name) | (Topic.slug == slug))
    )
    if dup.scalar_one_or_none() is not None:
        return ToolResult(
            False, f"同名或同 slug 的 topic 已存在：{name}", {"error": "duplicate"}
        )

    t = Topic(
        id=str(uuid.uuid4()),
        name=name,
        slug=slug,
        description=str(args.get("description") or ""),
        color=color_or_default(str(args.get("color") or "")),
        is_auto=bool(args.get("is_auto")),
    )
    ctx.session.add(t)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已创建 topic「{t.name}」（slug={t.slug}, is_auto={t.is_auto}）。",
        {"topic_id": t.id, "name": t.name, "slug": t.slug, "is_auto": t.is_auto},
    )


async def _tool_assign_paper_to_topic(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.topic import PaperTopic, Topic

    paper_id = str(args.get("paper_id") or "").strip()
    topic_id = str(args.get("topic_id") or "").strip()
    if not paper_id or not topic_id:
        return ToolResult(
            False, "缺少 paper_id 或 topic_id。", {"error": "missing_args"}
        )

    paper = await ctx.session.get(Paper, paper_id)
    if paper is None:
        return ToolResult(False, f"文献不存在：{paper_id}", {"error": "no_paper"})
    topic = await ctx.session.get(Topic, topic_id)
    if topic is None:
        return ToolResult(False, f"topic 不存在：{topic_id}", {"error": "no_topic"})

    try:
        rel = max(0.0, min(1.0, float(args.get("relevance", 1.0))))
    except (TypeError, ValueError):
        rel = 1.0

    rs = await ctx.session.execute(
        select(PaperTopic).where(
            (PaperTopic.paper_id == paper_id) & (PaperTopic.topic_id == topic_id)
        )
    )
    existing = rs.scalar_one_or_none()
    if existing is None:
        ctx.session.add(
            PaperTopic(
                paper_id=paper_id, topic_id=topic_id, relevance=rel, source="user"
            )
        )
    else:
        existing.relevance = max(existing.relevance, rel)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已把《{paper.title or paper_id}》归入主题「{topic.name}」（相关性 {rel:.2f}）。",
        {"paper_id": paper_id, "topic_id": topic_id, "relevance": rel},
    )


async def _tool_auto_classify_paper(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.topic_classifier import apply_classification, classify_paper

    paper_id = str(args.get("paper_id") or "").strip()
    if not paper_id:
        return ToolResult(False, "缺少 paper_id。", {"error": "missing_paper_id"})
    allow_new = bool(args.get("allow_new", True))

    paper = await ctx.session.get(Paper, paper_id)
    if paper is None:
        return ToolResult(False, f"文献不存在：{paper_id}", {"error": "no_paper"})

    cr = await classify_paper(ctx.session, paper_id, allow_new=allow_new)
    if cr is None:
        return ToolResult(
            False, "LLM 分类失败（详见日志）", {"error": "classifier_failed"}
        )

    out = await apply_classification(
        ctx.session, paper_id, cr, auto_create_new=allow_new, source="auto"
    )
    if out.get("topic_id") is None:
        return ToolResult(
            False,
            f"没找到合适主题（allow_new={allow_new}）。理由：{cr.reason}",
            {"reason": cr.reason, "applied": False},
        )

    note = "（新建主题）" if out.get("created_new") else ""
    return ToolResult(
        True,
        f"已把《{paper.title or paper_id}》归入「{out['topic_name']}」{note}（置信 {out['relevance']:.2f}：{out['reason']}）。",
        out,
    )


async def _tool_delete_topic(ctx: AgentContext, args: dict) -> ToolResult:
    from app.models.topic import Topic

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除 topic 会清除所有论文与该主题的关联（论文不删）。请先用 list_topics 让用户确认。confirmed=true 才执行。",
            {"error": "confirmation_required"},
        )
    topic_id = str(args.get("topic_id") or "").strip()
    if not topic_id:
        return ToolResult(False, "缺少 topic_id。", {"error": "missing_topic_id"})
    topic = await ctx.session.get(Topic, topic_id)
    if topic is None:
        return ToolResult(False, f"topic 不存在：{topic_id}", {"error": "no_topic"})
    name = topic.name
    await ctx.session.delete(topic)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已删除主题「{name}」（关联自动清理）。",
        {"topic_id": topic_id, "name": name},
    )


async def _tool_cluster_and_label_topics(ctx: AgentContext, args: dict) -> ToolResult:
    from app.agents.topic_clustering import (
        apply_clusters_as_topics,
        build_entity_index,
        compute_clusters,
        label_cluster,
    )

    try:
        min_shared = max(1, int(args.get("min_shared_entities") or 2))
    except (TypeError, ValueError):
        min_shared = 2
    try:
        min_jaccard = max(0.0, min(1.0, float(args.get("min_jaccard") or 0.0)))
    except (TypeError, ValueError):
        min_jaccard = 0.0
    try:
        min_size = max(1, int(args.get("min_cluster_size") or 1))
    except (TypeError, ValueError):
        min_size = 1
    confirmed = bool(args.get("confirmed"))

    idx = await build_entity_index(ctx.session)
    if not idx.paper_to_entities:
        return ToolResult(
            False,
            "库里还没有任何带图谱实体的论文。请先对相关论文跑 extract_knowledge_graph。",
            {"error": "no_graph_entities"},
        )

    clusters = compute_clusters(
        idx, min_shared_entities=min_shared, min_jaccard=min_jaccard
    )
    clusters = [c for c in clusters if len(c.paper_ids) >= min_size]

    preview = [
        {
            "size": len(c.paper_ids),
            "paper_ids": c.paper_ids[:5],  # 取头几条预览
            "sample_titles": [
                idx.paper_titles.get(pid, pid)[:60] for pid in c.paper_ids[:3]
            ],
            "top_entities": [
                idx.entity_names.get(eid, eid) for eid in c.shared_entities[:8]
            ],
        }
        for c in clusters
    ]
    total_clustered = sum(len(c.paper_ids) for c in clusters)

    if not confirmed:
        return ToolResult(
            True,
            f"[干跑] 共 {len(clusters)} 个簇，覆盖 {total_clustered} 篇论文。"
            f"传 confirmed=true 才会调 LLM 起名并落库（{len(clusters)} 次 LLM 调用）。",
            {
                "dry_run": True,
                "cluster_count": len(clusters),
                "total_clustered_papers": total_clustered,
                "clusters_preview": preview,
                "min_shared_entities": min_shared,
                "min_jaccard": min_jaccard,
            },
        )

    # confirmed：跑 LLM 命名 + 落库
    labels = []
    failed = 0
    for c in clusters:
        lbl = await label_cluster(c, idx)
        labels.append(lbl)
        if lbl is None:
            failed += 1

    out = await apply_clusters_as_topics(
        ctx.session, clusters, labels, source="cluster"
    )

    summary = (
        f"完成：{len(out['topics'])} 个 topic 已创建/复用，"
        f"{out['assigned_paper_links']} 条 paper→topic 关联落库。"
        f"LLM 命名失败 {out['skipped_clusters_label_failed']} 簇。"
    )
    return ToolResult(
        True,
        summary,
        {
            "dry_run": False,
            "cluster_count": len(clusters),
            "label_failures": failed,
            **out,
        },
    )


HANDLERS: dict[str, Any] = {
    "list_topics": _tool_list_topics,
    "create_topic": _tool_create_topic,
    "assign_paper_to_topic": _tool_assign_paper_to_topic,
    "auto_classify_paper": _tool_auto_classify_paper,
    "cluster_and_label_topics": _tool_cluster_and_label_topics,
    "delete_topic": _tool_delete_topic,
}
