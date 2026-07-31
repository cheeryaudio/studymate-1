# Skill management endpoints: list / get / create / update / delete.
# Builtin skills are read-only; user skills live in storage/skills/ and can be edited freely.
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agents.skill_loader import (
    AgentSkill,
    delete_user_skill,
    list_agent_skills,
    reload_skills_cache,
    render_skill_markdown,
    save_user_skill,
    validate_skill_id,
)

router = APIRouter()


class SkillOut(BaseModel):
    skill_id: str
    name: str
    description: str
    triggers: list[str] = []
    patterns: list[str] = []
    priority: int = 0
    playbook: list[dict[str, Any]] = []
    finish_from: str = "llm_once"
    finish_template: str = ""
    body: str = ""
    raw_markdown: str = ""
    source: Literal["builtin", "user"] = "builtin"


def _to_out(s: AgentSkill) -> SkillOut:
    return SkillOut(
        skill_id=s.skill_id,
        name=s.name,
        description=s.description,
        triggers=list(s.triggers),
        patterns=[p.pattern for p in s.patterns],
        priority=s.priority,
        playbook=[{"tool": st.tool, "args": dict(st.args)} for st in s.playbook],
        finish_from=s.finish_from,
        finish_template=s.finish_template,
        body=s.body,
        raw_markdown=s.raw_markdown,
        source=s.source,  # type: ignore[arg-type]
    )


class SkillListResponse(BaseModel):
    items: list[SkillOut]
    total: int


class SkillUpsertBody(BaseModel):
    skill_id: str = Field(..., description="仅小写字母/数字/连字符，2-64 字符")
    name: str
    description: str = ""
    triggers: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)
    priority: int = 0
    playbook: list[dict[str, Any]] = Field(default_factory=list)
    finish_from: Literal["last_tool", "compose", "template", "llm_once"] = "llm_once"
    finish_template: str = ""
    body: str = ""


class SkillRawUpsertBody(BaseModel):
    skill_id: str
    raw_markdown: str = Field(..., description="完整 SKILL.md（含 frontmatter）")


@router.get("", response_model=SkillListResponse)
def list_skills() -> SkillListResponse:
    items = [_to_out(s) for s in list_agent_skills()]
    return SkillListResponse(items=items, total=len(items))


@router.post("/reload")
def reload_skills() -> dict[str, Any]:
    reload_skills_cache()
    return {"reloaded": True, "count": len(list_agent_skills())}


@router.get("/{skill_id}", response_model=SkillOut)
def get_skill(skill_id: str) -> SkillOut:
    sid = skill_id.strip()
    for s in list_agent_skills():
        if s.skill_id == sid:
            return _to_out(s)
    raise HTTPException(status_code=404, detail="技能不存在")


@router.post("", response_model=SkillOut, status_code=201)
def create_skill(body: SkillUpsertBody) -> SkillOut:
    try:
        sid = validate_skill_id(body.skill_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    # 不允许覆盖同名 builtin（避免误操作）；用户得换一个 id
    for s in list_agent_skills():
        if s.skill_id == sid and s.source == "user":
            raise HTTPException(
                status_code=409, detail="该 skill_id 已存在；用 PATCH 更新"
            )
    md = render_skill_markdown(
        name=body.name,
        description=body.description,
        triggers=body.triggers,
        patterns=body.patterns,
        priority=body.priority,
        playbook=body.playbook,
        finish_from=body.finish_from,
        finish_template=body.finish_template,
        body=body.body,
    )
    save_user_skill(sid, md)
    return get_skill(sid)


@router.patch("/{skill_id}", response_model=SkillOut)
def update_skill(skill_id: str, body: SkillUpsertBody) -> SkillOut:
    sid = skill_id.strip()
    if body.skill_id and body.skill_id.strip() != sid:
        raise HTTPException(status_code=400, detail="URL 与 body 的 skill_id 不一致")
    current: AgentSkill | None = None
    for s in list_agent_skills():
        if s.skill_id == sid:
            current = s
            break
    if current is None:
        raise HTTPException(status_code=404, detail="技能不存在")
    if current.source == "builtin":
        raise HTTPException(
            status_code=403, detail="内置 skill 只读；可创建一个新 skill_id 来覆盖"
        )
    md = render_skill_markdown(
        name=body.name,
        description=body.description,
        triggers=body.triggers,
        patterns=body.patterns,
        priority=body.priority,
        playbook=body.playbook,
        finish_from=body.finish_from,
        finish_template=body.finish_template,
        body=body.body,
    )
    save_user_skill(sid, md)
    return get_skill(sid)


@router.post("/raw", response_model=SkillOut, status_code=201)
def upsert_skill_raw(body: SkillRawUpsertBody) -> SkillOut:
    """高级路径：直接提供完整 SKILL.md 文本。覆盖 user skill，永不覆盖 builtin。"""
    try:
        sid = validate_skill_id(body.skill_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    for s in list_agent_skills():
        if s.skill_id == sid and s.source == "builtin":
            raise HTTPException(
                status_code=403, detail="内置 skill 只读；请改用新 skill_id"
            )
    save_user_skill(sid, body.raw_markdown)
    return get_skill(sid)


@router.delete("/{skill_id}", status_code=204)
def remove_skill(skill_id: str) -> None:
    sid = skill_id.strip()
    for s in list_agent_skills():
        if s.skill_id == sid:
            if s.source == "builtin":
                raise HTTPException(status_code=403, detail="内置 skill 不可删除")
            ok = delete_user_skill(sid)
            if not ok:
                raise HTTPException(status_code=404, detail="技能目录不存在")
            return
    raise HTTPException(status_code=404, detail="技能不存在")
