# 预设技能（SKILL.md）：关键词 + 语义双通道匹配，跨多技能 top-K 同时注入。
from __future__ import annotations

import json
import math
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
    finish_from: str  # last_tool | compose | template | llm_once
    finish_template: str
    source: str = "builtin"  # builtin | user
    raw_markdown: str = ""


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


def _load_skill_file(skill_dir: Path, source: str = "builtin") -> AgentSkill | None:
    md_path = skill_dir / "SKILL.md"
    if not md_path.is_file():
        return None
    raw = md_path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw)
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
        source=source,
        raw_markdown=raw,
    )


def _user_skills_dir() -> Path:
    """用户在 UI 中编辑的 skill 存储于 storage/skills，跨容器重建保留。"""
    base = Path(get_settings().STORAGE_BASE_PATH or "./storage").resolve()
    p = base / "skills"
    p.mkdir(parents=True, exist_ok=True)
    return p


@lru_cache
def list_agent_skills() -> tuple[AgentSkill, ...]:
    skills: list[AgentSkill] = []
    seen_ids: set[str] = set()

    # 用户自定义优先（同 skill_id 时覆盖 builtin）
    user_dir = _user_skills_dir()
    if user_dir.is_dir():
        for child in sorted(user_dir.iterdir()):
            if not child.is_dir():
                continue
            skill = _load_skill_file(child, source="user")
            if skill:
                skills.append(skill)
                seen_ids.add(skill.skill_id)

    # builtin
    if _SKILLS_DIR.is_dir():
        for child in sorted(_SKILLS_DIR.iterdir()):
            if not child.is_dir():
                continue
            if child.name in seen_ids:
                continue
            skill = _load_skill_file(child, source="builtin")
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
    if skill_id == "compare-library" and any(
        k in text for k in ("对比", "比较", "vs", "VS", "区别")
    ):
        extra += 4.0
        tags.append("compare")
    if skill_id == "research-angles" and any(
        k in text
        for k in ("研究方向", "研究切入", "实验设计", "选题", "创新点", "可做的研究")
    ):
        extra += 5.0
        tags.append("research_angles")
    if skill_id == "task-status" and any(
        k in text for k in ("任务", "进度", "排队", "后台", "下完了吗", "执行状态")
    ):
        extra += 4.0
        tags.append("tasks")
    if skill_id == "knowledge-graph-all" and any(
        k in text for k in ("全库", "全部文献", "整个库")
    ):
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
    if skill_id == "library-overview" and any(
        k in text for k in ("多少篇", "几篇", "统计", "概况")
    ):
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
    if (
        skill_id == "external-search"
        and re.search(r"搜\s*\d*\s*篇", text)
        and "下载" in text
    ):
        extra += 5.0
        tags.append("search_n_download")
    if skill_id == "summarize-library" and any(
        k in text for k in ("总结", "盘点", "概况", "有啥", "有哪些方向")
    ):
        extra += 4.0
        tags.append("summarize")
    if skill_id == "list-local-papers" and "列出" in text:
        extra += 5.0
        tags.append("list")
    if skill_id == "analyze-paper" and any(k in text for k in ("分析", "精读", "解读")):
        extra += 4.0
        tags.append("analyze")
    if (
        skill_id == "analyze-paper"
        and "下载" in text
        and "搜" in text
        and "分析" not in text
    ):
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


def _resolve_value(
    val: Any, variables: dict[str, str], prior_results: list[Any]
) -> Any:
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
            lines.append(
                f"  {i}. {step.tool}  参数模板={json.dumps(step.args, ensure_ascii=False)}"
            )
    if s.body.strip():
        lines.append("\n--- 技能全文 ---\n" + s.body.strip())
    return "\n".join(lines)


def reload_skills_cache() -> None:
    list_agent_skills.cache_clear()
    # 清空语义缓存：下次 ensure_skill_embeddings 会重新算
    _SKILL_EMBED_CACHE.clear()
    global _SKILL_EMBED_SIGNATURE
    _SKILL_EMBED_SIGNATURE = None


_SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,63}$")


def validate_skill_id(skill_id: str) -> str:
    sid = (skill_id or "").strip().lower()
    if not _SKILL_ID_RE.match(sid):
        raise ValueError(
            "skill_id 仅允许小写字母/数字/连字符，2-64 字符，且不以连字符开头"
        )
    return sid


def save_user_skill(skill_id: str, raw_markdown: str) -> Path:
    """保存（或覆盖）用户 skill 的 SKILL.md。返回写入路径。"""
    sid = validate_skill_id(skill_id)
    user_dir = _user_skills_dir()
    target_dir = user_dir / sid
    target_dir.mkdir(parents=True, exist_ok=True)
    md_path = target_dir / "SKILL.md"
    md_path.write_text(raw_markdown, encoding="utf-8")
    reload_skills_cache()
    return md_path


def delete_user_skill(skill_id: str) -> bool:
    """删除用户 skill 目录。仅删用户态条目；builtin 永不删。"""
    sid = validate_skill_id(skill_id)
    target_dir = _user_skills_dir() / sid
    if not target_dir.is_dir():
        return False
    import shutil

    shutil.rmtree(target_dir)
    reload_skills_cache()
    return True


def render_skill_markdown(
    *,
    name: str,
    description: str,
    triggers: list[str],
    patterns: list[str],
    priority: int,
    playbook: list[dict[str, Any]] | None,
    finish_from: str,
    finish_template: str,
    body: str,
) -> str:
    """根据结构化字段生成 SKILL.md 文本（frontmatter + body）。"""
    triggers_str = ",".join(t.strip() for t in triggers if t.strip())
    patterns_str = "|".join(p.strip() for p in patterns if p.strip())
    playbook_json = json.dumps(playbook or [], ensure_ascii=False)
    lines = [
        "---",
        f"name: {name.strip()}",
        f"description: {description.strip()}",
        f"priority: {int(priority)}",
        f"triggers: {triggers_str}",
        f"patterns: {patterns_str}",
        f"playbook: {playbook_json}",
        f"finish_from: {finish_from.strip() or 'llm_once'}",
        f"finish_template: {finish_template.strip()}",
        "---",
        "",
        body.rstrip(),
        "",
    ]
    return "\n".join(lines)


# ---------- Semantic skill matching ----------
#
# 关键词触发覆盖不到的问法（用户换了同义词、用英语、绕弯子）会丢命中。
# 加一层语义通道：每个 skill 用 (name + description + triggers + body 截断) embed 一次，
# 用户消息也 embed 一次，cosine 相似度作为第二维分。最终排序 = 关键词分 + α·语义分。

# in-memory caches; cleared on reload or embed-model switch
_SKILL_EMBED_CACHE: dict[str, list[float]] = {}
_SKILL_EMBED_SIGNATURE: tuple[str, str] | None = None


def _skill_embed_text(skill: AgentSkill) -> str:
    triggers = ", ".join(skill.triggers[:12])
    body = (skill.body or "")[:400]
    return (
        f"name: {skill.name}\n"
        f"description: {skill.description}\n"
        f"triggers: {triggers}\n"
        f"body: {body}"
    )


def _current_embed_signature() -> tuple[str, str]:
    s = get_settings()
    return ((s.EMBED_PROVIDER or "").strip().lower(), (s.EMBED_MODEL or "").strip())


async def _ensure_skill_embeddings() -> bool:
    """如有必要，把所有 skill 的向量预计算到内存。返回 True 表示语义通道可用。"""
    global _SKILL_EMBED_SIGNATURE
    sig = _current_embed_signature()
    if not sig[0] or not sig[1]:
        return False
    if sig == _SKILL_EMBED_SIGNATURE and _SKILL_EMBED_CACHE:
        return True

    # 不同 embed 模型空间不可比；切换模型时强制重算
    if sig != _SKILL_EMBED_SIGNATURE:
        _SKILL_EMBED_CACHE.clear()

    try:
        from app.providers.registry import get_embed_provider

        skills = list_agent_skills()
        if not skills:
            return False
        texts = [_skill_embed_text(s) for s in skills]
        vectors = await get_embed_provider().embed(texts)
    except Exception as e:
        logger.warning(
            "[skill_loader] 预计算 skill embedding 失败，回退纯关键词匹配: %s", e
        )
        return False

    for skill, vec in zip(skills, vectors):
        _SKILL_EMBED_CACHE[skill.skill_id] = list(vec)
    _SKILL_EMBED_SIGNATURE = sig
    logger.info(
        "[skill_loader] 已为 %d 条 skill 预计算 embedding（%s/%s）",
        len(skills),
        sig[0],
        sig[1],
    )
    return True


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


@dataclass(frozen=True)
class SemanticSkillSignals:
    keyword_score: float
    semantic_score: float  # 0-1; 0 表示语义通道未启用
    combined_score: float
    matched_triggers: tuple[str, ...]


async def resolve_skills_top_k(
    user_message: str,
    *,
    k: int = 3,
    min_combined: float = 1.5,
) -> list[SkillMatch]:
    """返回最相关的最多 k 条 skill（按综合分降序）。空消息或无任何命中返回 []。

    综合分 = keyword_score + 5 * semantic_score
    （keyword 单关键词命中 2 分，正则命中 3 分；语义 cosine 0-1）。
    """
    settings = get_settings()
    if not getattr(settings, "CHAT_USE_SKILLS", True):
        return []
    text = (user_message or "").strip()
    if not text:
        return []

    skills = list_agent_skills()
    if not skills:
        return []

    # 1) 关键词通道（同步）
    keyword_signals: dict[str, tuple[float, list[str]]] = {}
    for skill in skills:
        score, matched = _score_skill(skill, text)
        if score > 0:
            keyword_signals[skill.skill_id] = (score, matched)

    # 2) 语义通道（异步；按需启用）
    semantic_signals: dict[str, float] = {}
    if await _ensure_skill_embeddings():
        try:
            from app.providers.registry import get_embed_provider

            vecs = await get_embed_provider().embed([text])
            query_vec = list(vecs[0]) if vecs else None
        except Exception as e:
            logger.warning("[skill_loader] 用户消息 embed 失败，本轮仅用关键词: %s", e)
            query_vec = None
        if query_vec:
            for skill in skills:
                sv = _SKILL_EMBED_CACHE.get(skill.skill_id)
                if not sv:
                    continue
                sim = _cosine(query_vec, sv)
                if sim > 0.0:
                    semantic_signals[skill.skill_id] = sim

    if not keyword_signals and not semantic_signals:
        return []

    candidates: list[tuple[AgentSkill, SemanticSkillSignals]] = []
    for skill in skills:
        kw_score, matched = keyword_signals.get(skill.skill_id, (0.0, []))
        sem_score = semantic_signals.get(skill.skill_id, 0.0)
        combined = kw_score + 5.0 * sem_score
        if combined < min_combined:
            continue
        candidates.append(
            (
                skill,
                SemanticSkillSignals(
                    keyword_score=kw_score,
                    semantic_score=sem_score,
                    combined_score=combined,
                    matched_triggers=tuple(matched),
                ),
            )
        )

    candidates.sort(key=lambda x: x[1].combined_score, reverse=True)
    out: list[SkillMatch] = []
    for skill, sig in candidates[: max(1, k)]:
        # matched_triggers 留语义信号供前端展示
        markers = list(sig.matched_triggers)
        if sig.semantic_score > 0:
            markers.append(f"semantic={sig.semantic_score:.2f}")
        out.append(
            SkillMatch(
                skill=skill,
                score=sig.combined_score,
                matched_triggers=tuple(markers),
            )
        )
    return out


def skill_guide_multi_prompt_block(matches: list[SkillMatch]) -> str:
    """多技能注入：第一条按完整 guide，后面的更精简，省 token。"""
    if not matches:
        return ""
    parts: list[str] = []
    for i, m in enumerate(matches):
        if i == 0:
            parts.append(skill_guide_prompt_block(m))
        else:
            s = m.skill
            extra_lines = [
                f"【备选技能 · {s.name}】（综合分 {m.score:.2f}）",
                f"匹配依据：{', '.join(m.matched_triggers[:5])}",
            ]
            if s.description:
                extra_lines.append(f"技能说明：{s.description}")
            if s.playbook:
                tools_seq = " → ".join(step.tool for step in s.playbook[:6])
                extra_lines.append(f"建议工具顺序：{tools_seq}")
            parts.append("\n".join(extra_lines))
    return "\n\n".join(parts)
