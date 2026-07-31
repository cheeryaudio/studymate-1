# AnalyzeAgent: produce structured JSON analysis of a paper.
#
# Relevance is scored against the user's recorded research focus (goal/fact memories),
# NOT against any hard-coded domain. If the user has no focus on record, we don't
# pretend to know — we default to a conservative pass-through score (0.7) so generic
# research isn't auto-rejected. This is the project-wide "studymate is a general research
# tool, not an ML-only tool" rule.
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.paper import Paper
from app.providers import get_llm_provider

# 用户没记录研究方向时的"放行"分。orchestrator/tasks 用 0.6 阈值；0.7 保证通过。
_DEFAULT_PASS_SCORE = 0.7


class AnalyzeAgent(BaseAgent):
    name = "analyze"

    async def run(self, input: dict) -> dict:
        paper_id = str(input["paper_id"])
        r = await self.db.execute(select(Paper).where(Paper.id == paper_id))
        paper = r.scalar_one_or_none()
        if paper is None:
            raise ValueError(f"Paper 不存在: {paper_id}")

        title = paper.title or ""
        abstract = paper.abstract or ""

        # 拉用户研究方向（goal / fact / 固定 preference 记忆）作相关性参照
        research_focus = ""
        try:
            from app.agents.memory_store import get_research_focus

            research_focus = await get_research_focus(self.db)
        except Exception as e:
            self.log(f"读 research focus 失败，按通用研究处理: {e}")

        has_focus = bool(research_focus.strip())
        if has_focus:
            score_field_doc = (
                '"relevance_score": <0.0-1.0 浮点数；'
                "评估该论文与下方"
                "**用户研究方向**的相关性，不与任何固定领域>"
            )
            relevance_block = (
                "评分标准：\n"
                "  1.0 直接相关（主题、方法或问题与用户方向高度吻合）\n"
                "  0.7 方向相邻\n"
                "  0.4 边缘相关（只共享关键词）\n"
                "  0.0 完全不相关\n\n"
                f"用户研究方向（长期记忆）：\n{research_focus}"
            )
        else:
            # 用户没记录方向时，**不让 LLM 自己评分**——直接由后端固定为 _DEFAULT_PASS_SCORE
            score_field_doc = "不输出 relevance_score 字段（系统会自行设默认值）"
            relevance_block = (
                "用户尚未记录研究方向，relevance_score 字段**不要输出**，"
                "由系统统一设默认通过分。"
                "不要假设用户研究 AI/ML 或任何特定领域。"
                "只输出客观的分析字段"
            )

        prompt = f"""你是学术研究助手。分析这篇论文：

标题：{title}
摘要：{abstract}

{relevance_block}

请输出 JSON 格式（仅输出 JSON，不要其他文字）：
{{
  {score_field_doc},
  "key_contributions": ["贡献1", "贡献2", "贡献3"],
  "research_gap": "该研究解决的问题或空白",
  "methodology": "核心方法简述",
  "potential_applications": ["应用1", "应用2"],
  "summary": "100字以内的中文摘要"
}}
"""

        try:
            llm = get_llm_provider()
            response = await llm.chat([{"role": "user", "content": prompt}])
            analysis = self._parse_json(response)
        except Exception as e:
            self.log(f"LLM 分析失败，使用降级: {e}")
            analysis = self._fallback_analysis(title, abstract, has_focus=has_focus)

        if has_focus:
            # LLM 可能给出 "relevance_score": null（key 在但值为 None），此时 .get 的默认值
            # 不生效 → float(None) 抛 TypeError（在 try 外，会让 analyze 任务失败、论文被误判
            # rejected）。显式兜底到默认通过分。
            raw_score = analysis.get("relevance_score", _DEFAULT_PASS_SCORE)
            try:
                score = (
                    float(raw_score) if raw_score is not None else _DEFAULT_PASS_SCORE
                )
            except (TypeError, ValueError):
                score = _DEFAULT_PASS_SCORE
        else:
            # 无焦点：强制默认通过分，覆盖 LLM 任意自作主张
            score = _DEFAULT_PASS_SCORE
            analysis["relevance_score"] = score
            analysis["_no_focus_default"] = True
        summary_blob = json.dumps(analysis, ensure_ascii=False)
        paper.relevance_score = score
        paper.analysis_summary = summary_blob
        await self.db.commit()

        return {"paper_id": paper_id, "relevance_score": score, "analysis": analysis}

    def _parse_json(self, text: str) -> dict[str, Any]:
        t = text.strip()
        if t.startswith("```"):
            t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.IGNORECASE)
            t = re.sub(r"\s*```$", "", t)
        return json.loads(t)

    def _fallback_analysis(
        self,
        title: str,
        abstract: str,
        *,
        has_focus: bool,
    ) -> dict[str, Any]:
        # 降级不再做 ML 词频；LLM 不可用时假设论文可用，让用户自己审
        summ = abstract[:100] + ("..." if len(abstract) > 100 else "")
        return {
            "relevance_score": _DEFAULT_PASS_SCORE,
            "key_contributions": ["（LLM 不可用，无法深度分析；已按默认通过处理）"],
            "research_gap": "（LLM 不可用）",
            "methodology": "（LLM 不可用）",
            "potential_applications": [],
            "summary": summ,
            "_fallback": True,
            "_had_focus": has_focus,
        }
