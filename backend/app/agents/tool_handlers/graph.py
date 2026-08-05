# Agent tool implementations grouped by domain.
from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select

from app.agents.tool_runtime import AgentContext, ToolResult
from app.models.paper import Paper, PaperStatus
from app.models.task import AgentTask, TaskStatus, TaskType
from app.queue import (
    enqueue_graph_batch,
    enqueue_graph_task,
)
from app.utils.logger import get_logger

logger = get_logger("app.agents.agent_executor")


async def _tool_extract_graph(ctx: AgentContext, args: dict) -> ToolResult:

    if args.get("all_vectorized"):
        result = await ctx.session.execute(
            select(Paper.id).where(Paper.status == PaperStatus.vectorized)
        )
        paper_ids = [row[0] for row in result.all()]
        if not paper_ids:
            return ToolResult(False, "没有已向量化文献。", {})
        task_ids = []
        for pid in paper_ids:
            tid = str(uuid.uuid4())
            task_ids.append(tid)
            ctx.session.add(
                AgentTask(
                    id=tid,
                    task_type=TaskType.graph,
                    status=TaskStatus.pending,
                    input_data={"paper_id": pid},
                    related_paper_id=pid,
                )
            )
        await ctx.session.commit()
        await enqueue_graph_batch(task_ids, paper_ids, 2)
        return ToolResult(
            True,
            f"已为 {len(paper_ids)} 篇文献排队图谱抽取。",
            {"count": len(paper_ids)},
        )

    pid = str(args.get("paper_id") or "").strip()
    if not pid:
        return ToolResult(False, "请提供 paper_id 或 all_vectorized=true。", {})
    task_id = str(uuid.uuid4())
    ctx.session.add(
        AgentTask(
            id=task_id,
            task_type=TaskType.graph,
            status=TaskStatus.pending,
            input_data={"paper_id": pid},
            related_paper_id=pid,
        )
    )
    await ctx.session.commit()
    await enqueue_graph_task(task_id, pid)
    return ToolResult(True, f"已排队图谱抽取任务 {task_id}。", {"task_id": task_id})


async def _tool_get_graph_data(ctx: AgentContext, args: dict) -> ToolResult:
    import json as _json

    from app.models.graph import GraphEntity, GraphRelation

    paper_id = (args.get("paper_id") or "").strip() or None
    try:
        min_importance = float(args.get("min_importance", 0.6))
    except (TypeError, ValueError):
        min_importance = 0.6
    min_importance = max(0.0, min(1.0, min_importance))
    types_raw = (args.get("entity_types") or "").strip()
    types_set = (
        {x.strip() for x in types_raw.split(",") if x.strip()} if types_raw else None
    )

    stmt_e = select(GraphEntity).where(GraphEntity.importance_score >= min_importance)
    if types_set:
        stmt_e = stmt_e.where(GraphEntity.type.in_(types_set))
    rs = await ctx.session.execute(stmt_e)
    entities = list(rs.scalars().all())

    def _papers_of(raw: Any) -> list[str]:
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(x) for x in raw]
        try:
            parsed = _json.loads(str(raw))
            return [str(x) for x in parsed] if isinstance(parsed, list) else []
        except Exception:
            return []

    nodes: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    for e in entities:
        if paper_id and paper_id not in _papers_of(e.paper_ids):
            continue
        nodes.append(
            {
                "id": e.id,
                "name": e.name,
                "type": e.type,
                "importance_score": e.importance_score,
            }
        )
        node_ids.add(e.id)

    rs_r = await ctx.session.execute(select(GraphRelation))
    relations = list(rs_r.scalars().all())
    links: list[dict[str, Any]] = []
    for rel in relations:
        if rel.source_id not in node_ids or rel.target_id not in node_ids:
            continue
        if paper_id and paper_id not in _papers_of(rel.paper_ids):
            continue
        links.append(
            {
                "source": rel.source_id,
                "target": rel.target_id,
                "relation": rel.relation_type,
            }
        )

    summary = f"图谱：{len(nodes)} 节点 / {len(links)} 边"
    if paper_id:
        summary += f"（focus={paper_id}）"
    return ToolResult(
        True,
        summary,
        {
            "nodes": nodes[:200],
            "links": links[:400],
            "stats": {"nodes": len(nodes), "links": len(links)},
        },
    )


async def _tool_delete_graph_entity(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import delete as _sa_delete

    from app.models.graph import GraphEntity, GraphRelation

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "删除图谱节点不可恢复，且会一并清除该节点的所有关系。请先描述该节点含义，得到用户确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    eid = str(args.get("entity_id") or "").strip()
    if not eid:
        return ToolResult(False, "缺少 entity_id。", {"error": "missing_entity_id"})
    entity = await ctx.session.get(GraphEntity, eid)
    if entity is None:
        return ToolResult(False, f"实体不存在：{eid}", {"entity_id": eid})
    name = entity.name
    await ctx.session.execute(
        _sa_delete(GraphRelation).where(
            (GraphRelation.source_id == eid) | (GraphRelation.target_id == eid)
        )
    )
    await ctx.session.delete(entity)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已永久删除图谱节点「{name}」及其关联关系。",
        {"entity_id": eid, "name": name},
    )


async def _tool_merge_graph_entities(ctx: AgentContext, args: dict) -> ToolResult:
    from sqlalchemy import or_ as _or

    from app.models.graph import GraphEntity, GraphRelation

    if not args.get("confirmed"):
        return ToolResult(
            False,
            "合并图谱实体不可恢复（源实体会被删）。请先告知用户具体合并方案，"
            "得到明确确认后再传 confirmed=true。",
            {"error": "confirmation_required"},
        )
    raw_src = args.get("source_ids") or []
    if isinstance(raw_src, str):
        raw_src = [raw_src]
    source_ids = [str(x).strip() for x in raw_src if str(x).strip()]
    target_id = str(args.get("target_id") or "").strip()
    if not source_ids or not target_id:
        return ToolResult(
            False, "source_ids 与 target_id 都必填。", {"error": "missing_args"}
        )
    if target_id in source_ids:
        return ToolResult(
            False, "target_id 不能在 source_ids 里。", {"error": "self_merge"}
        )

    target = await ctx.session.get(GraphEntity, target_id)
    if target is None:
        return ToolResult(
            False, f"target 实体不存在：{target_id}", {"error": "no_target"}
        )

    # 取并集 paper_ids
    def _paper_id_list(raw: Any) -> list[str]:
        if not raw:
            return []
        if isinstance(raw, list):
            return [str(x) for x in raw if x]
        try:
            p = json.loads(str(raw))
            return [str(x) for x in p if x] if isinstance(p, list) else []
        except Exception:
            return []

    merged_pids: set[str] = set(_paper_id_list(target.paper_ids))
    merged_aliases: set[str] = set(_paper_id_list(target.aliases))
    deleted = []
    relations_redirected = 0
    for sid in source_ids:
        src = await ctx.session.get(GraphEntity, sid)
        if src is None:
            continue
        merged_pids.update(_paper_id_list(src.paper_ids))
        merged_aliases.update(_paper_id_list(src.aliases))
        # 加 source 的 name 作为 target 的 alias（保留原名供匹配）
        if src.name and src.name != target.name:
            merged_aliases.add(src.name)
        # 把指向 src 的关系全部 redirect 到 target
        rs = await ctx.session.execute(
            select(GraphRelation).where(
                _or(GraphRelation.source_id == sid, GraphRelation.target_id == sid)
            )
        )
        for rel in rs.scalars().all():
            if rel.source_id == sid:
                rel.source_id = target_id
            if rel.target_id == sid:
                rel.target_id = target_id
            relations_redirected += 1
        deleted.append({"entity_id": sid, "name": src.name})
        await ctx.session.delete(src)

    target.paper_ids = json.dumps(sorted(merged_pids), ensure_ascii=False)
    target.aliases = json.dumps(sorted(merged_aliases), ensure_ascii=False)
    await ctx.session.commit()
    return ToolResult(
        True,
        f"已合并 {len(deleted)} 个实体到「{target.name}」；迁移 {relations_redirected} 条关系；"
        f"合并后 paper_ids 共 {len(merged_pids)} 个、aliases {len(merged_aliases)} 个。",
        {
            "target_id": target_id,
            "target_name": target.name,
            "deleted_entities": deleted,
            "relations_redirected": relations_redirected,
            "paper_ids_count": len(merged_pids),
            "aliases_count": len(merged_aliases),
        },
    )


HANDLERS: dict[str, Any] = {
    "merge_graph_entities": _tool_merge_graph_entities,
    "extract_knowledge_graph": _tool_extract_graph,
    "get_graph_data": _tool_get_graph_data,
    "delete_graph_entity": _tool_delete_graph_entity,
}
