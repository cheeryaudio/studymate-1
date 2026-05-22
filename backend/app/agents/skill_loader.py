# 预设技能（SKILL.md）：关键词匹配 + 固定 playbook，避免同类任务每轮让 LLM 重新规划。
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.rag.library_helpers import (
    extract_library_search_topic,
    is_library_presence_query,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)

_SKILLS_DIR = Path(__file__).resolve().parent / "skills"


@dataclass(frozen=True)
class PlaybookStep:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentSkill:
    skill_id: str
    name: str
    description: str
    triggers: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]
    priority: int
    playbook: tuple[PlaybookStep, ...]
    body: str
    finish_from: str  # last_tool | compose | template
    finish_template: str


@dataclass(frozen=True)
class SkillMatch:
    skill: AgentSkill
    score: float
    matched_triggers: tuple[str, ...]


def _split_csv(value: str) -> list[str]:
    return [p.strip() for p in value.split(",") if p.strip()]


def _split_patterns(value: str) -> list[str]:
    """patterns 字段仅用 | 分隔，避免正则里的逗号被误切。"""
    return [p.strip() for p in value.split("|") if p.strip()]


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    text = raw.strip()
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    fm_block, body = parts[1], parts[2].strip()
    meta: dict[str, str] = {}
    for line in fm_block.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        key, val = s.split(":", 1)
        meta[key.strip().lower()] = val.strip()
    return meta, body


def _parse_playbook(raw: str) -> list[PlaybookStep]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.warning("[skill_loader] invalid playbook JSON: %s", e)
        return []
    if not isinstance(data, list):
        return []
    steps: list[PlaybookStep] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or "").strip()
        if not tool:
            continue
        args = item.get("args")
        if not isinstance(args, dict):
            args = {}
        steps.append(PlaybookStep(tool=tool, args=dict(args)))
    return steps


def _load_skill_file(skill_dir: Path) -> AgentSkill | None:
    md_path = skill_dir / "SKILL.md"
    if not md_path.is_file():
        return None
    meta, body = _parse_frontmatter(md_path.read_text(encoding="utf-8"))
    name = meta.get("name") or skill_dir.name
    description = meta.get("description") or ""
    triggers = tuple(_split_csv(meta.get("triggers", "")))
    pattern_raw = meta.get("patterns") or meta.get("pattern") or ""
    patterns: list[re.Pattern[str]] = []
    for p in _split_patterns(pattern_raw):
        try:
            patterns.append(re.compile(p, re.IGNORECASE))
        except re.error:
            logger.warning("[skill_loader] bad pattern %r in %s", p, skill_dir.name)
    try:
        priority = int(meta.get("priority") or "0")
    except ValueError:
        priority = 0
    playbook = tuple(_parse_playbook(meta.get("playbook") or ""))
    finish_from = (meta.get("finish_from") or "last_tool").strip().lower()
    finish_template = meta.get("finish_template") or ""
    return AgentSkill(
        skill_id=skill_dir.name,
        name=name,
        description=description,
        triggers=triggers,
        patterns=tuple(patterns),
        priority=priority,
        playbook=playbook,
        body=body,
        finish_from=finish_from,
        finish_template=finish_template,
    )


@lru_cache
def list_agent_skills() -> tuple[AgentSkill, ...]:
    if not _SKILLS_DIR.is_dir():
        return ()
    skills: list[AgentSkill] = []
    for child in sorted(_SKILLS_DIR.iterdir()):
        if not child.is_dir():
            continue
        skill = _load_skill_file(child)
        if skill:
            skills.append(skill)
    skills.sort(key=lambda s: (-s.priority, s.name))
    return tuple(skills)


def _mentions_local_library(text: str) -> bool:
    lower = text.lower()
    return any(
        k in lower or k in text
        for k in (
            "文献库",
            "本地库",
            "本地文献",
            "已入库",
            "已下载",
            "库里",
            "我们库",
            "库内",
            "库中",
            "我的文献",
            "vectorized",
            "向量化",
        )
    )


def _skill_specific_boost(skill_id: str, text: str) -> tuple[float, list[str]]:
    """补充匹配分，降低「外网搜」与「查本地库」等场景误触。"""
    lower = text.lower()
    extra = 0.0
    tags: list[str] = []

    if skill_id == "check-local-library" and is_library_presence_query(text):
        extra += 5.0
        tags.append("library_presence")
    if skill_id == "compare-library" and any(k in text for k in ("对比", "比较", "vs", "VS", "区别")):
        extra += 4.0
        tags.append("compare")
    if skill_id == "research-angles" and any(
        k in text for k in ("研究方向", "研究切入", "实验设计", "选题", "创新点", "可做的研究")
    ):
        extra += 5.0
        tags.append("research_angles")
    if skill_id == "task-status" and any(
        k in text for k in ("任务", "进度", "排队", "后台", "下完了吗", "执行状态")
    ):
        extra += 4.0
        tags.append("tasks")
    if skill_id == "knowledge-graph-all" and any(k in text for k in ("全库", "全部文献", "整个库")):
        extra += 3.0
        tags.append("graph_all")
    if skill_id == "knowledge-graph" and any(
        k in text for k in ("图谱", "知识图谱", "实体", "关系抽取")
    ):
        extra += 3.0
        tags.append("graph")
    if skill_id == "full-search-pipeline" and any(
        k in text for k in ("一条龙", "批量", "检索并下载", "下载并分析", "自动流水线")
    ):
        extra += 4.0
        tags.append("pipeline")
    if skill_id == "library-overview" and any(k in text for k in ("多少篇", "几篇", "统计", "概况")):
        extra += 3.0
        tags.append("stats")
    if skill_id == "external-search" and _mentions_local_library(text):
        extra -= 8.0
        tags.append("local_context_penalty")
    if skill_id == "external-search" and any(
        k in lower for k in ("arxiv", "pubmed", "外网", "新论文", "网上搜")
    ):
        extra += 3.0
        tags.append("external")
    if skill_id == "external-search" and re.search(r"搜\s*\d*\s*篇", text) and "下载" in text:
        extra += 5.0
        tags.append("search_n_download")
    if skill_id == "summarize-library" and any(k in text for k in ("总结", "盘点", "概况", "有啥", "有哪些方向")):
        extra += 4.0
        tags.append("summarize")
    if skill_id == "list-local-papers" and "列出" in text:
        extra += 5.0
        tags.append("list")
    if skill_id == "analyze-paper" and any(k in text for k in ("分析", "精读", "解读")):
        extra += 4.0
        tags.append("analyze")
    if skill_id == "analyze-paper" and "下载" in text and "搜" in text and "分析" not in text:
        extra -= 6.0
        tags.append("not_analyze")
    return extra, tags


def _score_skill(skill: AgentSkill, message: str) -> tuple[float, list[str]]:
    text = message.strip()
    if not text:
        return 0.0, []
    lower = text.lower()
    score = 0.0
    matched: list[str] = []
    for trig in skill.triggers:
        t = trig.strip()
        if not t:
            continue
        if t.lower() in lower or t in text:
            score += 2.0
            matched.append(t)
    for pat in skill.patterns:
        if pat.search(text):
            score += 3.0
            matched.append(pat.pattern)
    boost, boost_tags = _skill_specific_boost(skill.skill_id, text)
    score += boost
    matched.extend(boost_tags)
    return score, matched


def resolve_skill(user_message: str) -> SkillMatch | None:
    """按关键词/正则匹配技能，不调用 LLM。"""
    settings = get_settings()
    if not getattr(settings, "CHAT_USE_SKILLS", True):
        return None
    text = (user_message or "").strip()
    if not text:
        return None
    best: SkillMatch | None = None
    for skill in list_agent_skills():
        score, matched = _score_skill(skill, text)
        if score <= 0:
            continue
        if best is None or score > best.score:
            best = SkillMatch(skill=skill, score=score, matched_triggers=tuple(matched))
    return best


def skill_playbook_enabled() -> bool:
    return bool(getattr(get_settings(), "CHAT_SKILL_PLAYBOOK", True))


_PAPER_ID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.I,
)


def build_skill_variables(user_message: str) -> dict[str, str]:
    topic = extract_library_search_topic(user_message) or user_message.strip()
    vars_out: dict[str, str] = {
        "$user_message": user_message.strip(),
        "$topic": topic,
        "$query": topic,
    }
    pid = _PAPER_ID_RE.search(user_message or "")
    if pid:
        vars_out["$paper_id"] = pid.group(0)
    return vars_out


def resolve_playbook_args(
    args: dict[str, Any],
    variables: dict[str, str],
    prior_results: list[Any],
) -> dict[str, Any]:
    """将 $topic 等占位符替换为实际参数；支持 $prev.papers[0].paper_id。"""
    out: dict[str, Any] = {}
    for key, val in args.items():
        out[key] = _resolve_value(val, variables, prior_results)
    return out


def _resolve_value(val: Any, variables: dict[str, str], prior_results: list[Any]) -> Any:
    if isinstance(val, str):
        if val in variables:
            return variables[val]
        if val.startswith("$prev."):
            return _resolve_prev_path(val[6:], prior_results)
        return val
    if isinstance(val, dict):
        return {k: _resolve_value(v, variables, prior_results) for k, v in val.items()}
    if isinstance(val, list):
        return [_resolve_value(v, variables, prior_results) for v in val]
    return val


def _resolve_prev_path(path: str, prior_results: list[Any]) -> Any:
    if not prior_results:
        return ""
    data = prior_results[-1].data if hasattr(prior_results[-1], "data") else {}
    cur: Any = data
    for part in path.split("."):
        if part.endswith("]") and "[" in part:
            key, idx_part = part.split("[", 1)
            idx = int(idx_part.rstrip("]"))
            if key:
                cur = cur.get(key) if isinstance(cur, dict) else None
            if isinstance(cur, list) and 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                return ""
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return ""
    return cur if cur is not None else ""


def skill_guide_prompt_block(match: SkillMatch) -> str:
    """注入系统提示：按技能文档执行，勿重新发明流程。"""
    s = match.skill
    lines = [
        f"【已匹配预设技能 · {s.name}】",
        f"匹配依据：{', '.join(match.matched_triggers[:5])}",
        "请严格按下列技能步骤选择工具并传参，不要重新设计流程或跳过步骤。",
    ]
    if s.description:
        lines.append(f"技能说明：{s.description}")
    if s.playbook:
        lines.append("固定工具顺序（须一致）：")
        for i, step in enumerate(s.playbook, 1):
            lines.append(f"  {i}. {step.tool}  参数模板={json.dumps(step.args, ensure_ascii=False)}")
    if s.body.strip():
        lines.append("\n--- 技能全文 ---\n" + s.body.strip())
    return "\n".join(lines)


def reload_skills_cache() -> None:
    list_agent_skills.cache_clear()
