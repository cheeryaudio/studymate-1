# AnalyzeAgent：调用 LLM 产出结构化 JSON 分析，失败时关键词降级评分。
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.paper import Paper
from app.providers import get_llm_provider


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

        prompt = f"""你是学术研究助手。根据以下论文信息进行分析：

标题：{title}
摘要：{abstract}

请输出 JSON 格式（仅输出 JSON，不要其他文字），结构如下：
{{
  "relevance_score": <0.0-1.0 浮点数，表示与当前 AI/ML 研究的相关性>,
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
            analysis = self._fallback_analysis(title, abstract)

        score = float(analysis.get("relevance_score", 0.5))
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

    def _fallback_analysis(self, title: str, abstract: str) -> dict[str, Any]:
        keywords = [
            "neural",
            "learning",
            "model",
            "transformer",
            "attention",
            "language",
            "vision",
            "training",
            "dataset",
            "benchmark",
        ]
        text = (title + " " + abstract).lower()
        score = min(sum(text.count(k) for k in keywords) / 20.0, 1.0)
        summ = abstract[:100] + ("..." if len(abstract) > 100 else "")
        return {
            "relevance_score": round(score, 2),
            "key_contributions": ["（LLM未配置或调用失败，无法深度分析）"],
            "research_gap": "（LLM未配置或调用失败，无法深度分析）",
            "methodology": "（LLM未配置或调用失败，无法深度分析）",
            "potential_applications": [],
            "summary": summ,
        }
