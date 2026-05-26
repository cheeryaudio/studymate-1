# 实验设计计划 API：自动 upsert + 字段级 Allen 协助填写 + 导出到写作区文档。
from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings, llm_is_ready
from app.database import get_db
from app.models.document import Document, DocumentSection
from app.models.experiment_plan import ExperimentPlan
from app.models.paper import Paper
from app.models.workspace import Workspace, WorkspacePaper
from app.providers import get_llm_provider
from app.rag.retriever import Retriever

router = APIRouter()


PlanField = Literal[
    "research_question",
    "hypothesis",
    "variables_independent",
    "variables_dependent",
    "variables_control",
    "method",
    "data_sources",
    "metrics",
    "baselines",
    "risks",
]

# 字段标签 + 提问模板（用于 Allen 协助填写）
FIELD_LABEL: dict[str, str] = {
    "research_question": "研究问题",
    "hypothesis": "研究假设",
    "variables_independent": "自变量",
    "variables_dependent": "因变量",
    "variables_control": "控制变量",
    "method": "方法 / 实验流程",
    "data_sources": "数据来源",
    "metrics": "评估指标",
    "baselines": "Baseline / 对照方法",
    "risks": "风险与对策",
}

FIELD_PROMPT: dict[str, str] = {
    "research_question": "针对该研究方向，提出一个聚焦、可验证的研究问题（一句话）。",
    "hypothesis": "基于研究问题与已知工作，写出 1–3 条可证伪的研究假设。",
    "variables_independent": "列出本实验需要操纵的自变量及其取值范围或处理水平。",
    "variables_dependent": "列出本实验需要测量的因变量与其度量方式。",
    "variables_control": "列出需要控制的混杂变量与控制策略。",
    "method": "给出可执行的实验流程：数据准备 → 模型/算法选择 → 训练/采样 → 评估，分步骤、具体到操作。",
    "data_sources": "推荐合适的公开/可获取数据集或数据采集方式，注明规模与许可。",
    "metrics": "给出评估指标及其计算方式；要求能够反映研究假设的验证条件。",
    "baselines": "给出 2–4 个有代表性的 baseline 方法，说明为何这样选。",
    "risks": "指出可能的失败点（数据、训练、评估、外部依赖等）与对应缓解策略。",
}


class ExperimentPlanOut(BaseModel):
    id: str
    workspace_id: str
    research_question: str = ""
    hypothesis: str = ""
    variables_independent: str = ""
    variables_dependent: str = ""
    variables_control: str = ""
    method: str = ""
    data_sources: str = ""
    metrics: str = ""
    baselines: str = ""
    risks: str = ""
    updated_at: Optional[str] = None


class ExperimentPlanUpdateBody(BaseModel):
    research_question: Optional[str] = None
    hypothesis: Optional[str] = None
    variables_independent: Optional[str] = None
    variables_dependent: Optional[str] = None
    variables_control: Optional[str] = None
    method: Optional[str] = None
    data_sources: Optional[str] = None
    metrics: Optional[str] = None
    baselines: Optional[str] = None
    risks: Optional[str] = None


class AiFillBody(BaseModel):
    field: PlanField
    extra_instruction: Optional[str] = Field(default=None, max_length=500)


class AiFillResponse(BaseModel):
    field: PlanField
    suggestion: str


class ExportBody(BaseModel):
    title: Optional[str] = None
    # target_doc_id 为空则新建文档；否则追加到指定文档的 method 节（若无则新增）。
    target_doc_id: Optional[str] = None


class ExportResponse(BaseModel):
    doc_id: str
    section_id: str
    created_doc: bool


def _to_out(p: ExperimentPlan) -> ExperimentPlanOut:
    return ExperimentPlanOut(
        id=p.id,
        workspace_id=p.workspace_id,
        research_question=p.research_question or "",
        hypothesis=p.hypothesis or "",
        variables_independent=p.variables_independent or "",
        variables_dependent=p.variables_dependent or "",
        variables_control=p.variables_control or "",
        method=p.method or "",
        data_sources=p.data_sources or "",
        metrics=p.metrics or "",
        baselines=p.baselines or "",
        risks=p.risks or "",
        updated_at=p.updated_at.isoformat() if p.updated_at else None,
    )


async def _get_or_create(session: AsyncSession, workspace_id: str) -> ExperimentPlan:
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    rs = await session.execute(
        select(ExperimentPlan).where(ExperimentPlan.workspace_id == workspace_id)
    )
    plan = rs.scalar_one_or_none()
    if plan is None:
        plan = ExperimentPlan(
            id=str(uuid.uuid4()),
            workspace_id=workspace_id,
            research_question=(ws.research_question or "").strip(),
        )
        session.add(plan)
        await session.commit()
        await session.refresh(plan)
    return plan


@router.get("", response_model=ExperimentPlanOut)
async def get_plan(
    workspace_id: str,
    session: AsyncSession = Depends(get_db),
) -> ExperimentPlanOut:
    plan = await _get_or_create(session, workspace_id)
    return _to_out(plan)


@router.patch("/{plan_id}", response_model=ExperimentPlanOut)
async def update_plan(
    plan_id: str,
    body: ExperimentPlanUpdateBody,
    session: AsyncSession = Depends(get_db),
) -> ExperimentPlanOut:
    plan = await session.get(ExperimentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="实验计划不存在")
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        if v is None:
            continue
        setattr(plan, k, v)
    await session.commit()
    await session.refresh(plan)
    return _to_out(plan)


async def _workspace_paper_context(
    session: AsyncSession, workspace_id: str, limit: int = 6
) -> str:
    """收集本工作区论文的"标题 + 摘要片段"作为 LLM 上下文。"""
    rs = await session.execute(
        select(Paper)
        .join(WorkspacePaper, WorkspacePaper.paper_id == Paper.id)
        .where(WorkspacePaper.workspace_id == workspace_id)
        .limit(limit)
    )
    lines: list[str] = []
    for p in rs.scalars().all():
        title = (p.title or "").strip() or "(无标题)"
        abst = (p.abstract or "").strip().replace("\n", " ")[:400]
        lines.append(f"- {title}\n  {abst}")
    return "\n".join(lines) if lines else "（工作区暂未挂载论文）"


def _plan_state_snippet(plan: ExperimentPlan) -> str:
    parts: list[str] = []
    for k, label in FIELD_LABEL.items():
        v = (getattr(plan, k) or "").strip()
        if not v:
            continue
        parts.append(f"【{label}】\n{v}")
    return "\n\n".join(parts) if parts else "（计划其余字段尚未填写）"


@router.post("/{plan_id}/ai-fill", response_model=AiFillResponse)
async def ai_fill(
    plan_id: str,
    body: AiFillBody,
    session: AsyncSession = Depends(get_db),
) -> AiFillResponse:
    plan = await session.get(ExperimentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="实验计划不存在")
    if not llm_is_ready(get_settings()):
        raise HTTPException(status_code=503, detail="LLM 未配置")

    field = body.field
    if field not in FIELD_LABEL:
        raise HTTPException(status_code=400, detail="未知字段")

    ws_context = await _workspace_paper_context(session, plan.workspace_id)
    plan_snippet = _plan_state_snippet(plan)

    # 用研究问题（若已填）作为 RAG 检索 query，否则用字段标签
    rag_query = (plan.research_question or "").strip() or FIELD_LABEL[field]
    rag_chunks: list[str] = []
    try:
        chunks = await Retriever().retrieve(rag_query, top_k=4)
        for c in chunks:
            text = str(c.get("text") or "").strip()
            if text:
                rag_chunks.append(text[:600])
    except Exception:
        # RAG 不可用不阻断字段填写
        pass
    rag_block = "\n\n".join(f"- {c}" for c in rag_chunks) if rag_chunks else "（无）"

    extra = (body.extra_instruction or "").strip()
    extra_block = f"\n额外要求：{extra}\n" if extra else ""

    prompt = (
        f"你是学术研究方法学顾问。请基于以下上下文，为「{FIELD_LABEL[field]}」一栏给出一段可直接采纳的内容。\n"
        f"输出要求：中文，简明、具体、可执行；不要重复其他字段；不要解释；只输出该栏内容。\n"
        f"{extra_block}\n"
        f"## 字段指示\n{FIELD_PROMPT[field]}\n\n"
        f"## 当前实验计划其他字段\n{plan_snippet}\n\n"
        f"## 工作区关联文献\n{ws_context}\n\n"
        f"## 文献库相关片段（RAG）\n{rag_block}\n\n"
        f"请直接输出「{FIELD_LABEL[field]}」一栏的建议正文："
    )
    llm = get_llm_provider()
    text = await llm.chat([{"role": "user", "content": prompt}])
    suggestion = (text or "").strip()
    if not suggestion:
        raise HTTPException(status_code=502, detail="LLM 返回为空")
    return AiFillResponse(field=field, suggestion=suggestion)


def _plan_to_markdown(plan: ExperimentPlan) -> str:
    parts: list[str] = ["# 实验设计计划", ""]
    sections = [
        ("研究问题", plan.research_question),
        ("研究假设", plan.hypothesis),
        ("自变量", plan.variables_independent),
        ("因变量", plan.variables_dependent),
        ("控制变量", plan.variables_control),
        ("方法 / 实验流程", plan.method),
        ("数据来源", plan.data_sources),
        ("评估指标", plan.metrics),
        ("Baseline / 对照方法", plan.baselines),
        ("风险与对策", plan.risks),
    ]
    for title, body in sections:
        body = (body or "").strip()
        if not body:
            continue
        parts.append(f"## {title}")
        parts.append("")
        parts.append(body)
        parts.append("")
    return "\n".join(parts).strip() + "\n"


@router.post("/{plan_id}/export-to-document", response_model=ExportResponse)
async def export_to_document(
    plan_id: str,
    body: ExportBody,
    session: AsyncSession = Depends(get_db),
) -> ExportResponse:
    plan = await session.get(ExperimentPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="实验计划不存在")
    markdown = _plan_to_markdown(plan)
    if body.target_doc_id:
        doc = await session.get(Document, body.target_doc_id)
        if doc is None or doc.workspace_id != plan.workspace_id:
            raise HTTPException(status_code=404, detail="目标文档不存在或不在本工作区")
        # 查找 method 节；没有就新增一节
        rs = await session.execute(
            select(DocumentSection)
            .where(DocumentSection.doc_id == doc.id)
            .where(DocumentSection.kind == "method")
        )
        sec = rs.scalars().first()
        if sec is None:
            # 追加到末尾
            rs2 = await session.execute(
                select(DocumentSection.order_index)
                .where(DocumentSection.doc_id == doc.id)
                .order_by(DocumentSection.order_index.desc())
                .limit(1)
            )
            last_idx = rs2.scalar() or -1
            sec = DocumentSection(
                id=str(uuid.uuid4()),
                doc_id=doc.id,
                kind="method",
                title="方法（来自实验设计）",
                order_index=int(last_idx) + 1,
                content=markdown,
            )
            session.add(sec)
        else:
            existing = (sec.content or "").rstrip()
            sec.content = (existing + "\n\n" + markdown) if existing else markdown
        await session.commit()
        return ExportResponse(doc_id=doc.id, section_id=sec.id, created_doc=False)
    # 新建文档
    title = (body.title or "实验设计计划").strip() or "实验设计计划"
    doc = Document(
        id=str(uuid.uuid4()),
        workspace_id=plan.workspace_id,
        title=title,
    )
    session.add(doc)
    await session.flush()
    sec = DocumentSection(
        id=str(uuid.uuid4()),
        doc_id=doc.id,
        kind="method",
        title="实验设计",
        order_index=0,
        content=markdown,
    )
    session.add(sec)
    await session.commit()
    return ExportResponse(doc_id=doc.id, section_id=sec.id, created_doc=True)
