from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from sqlalchemy import select

from app.agents.base import BaseAgent
from app.models.graph import GraphEntity, GraphRelation
from app.models.paper import Paper
from app.providers import get_llm_provider

ALLOWED_ENTITY_TYPES = {
    "Method",
    "Dataset",
    "Task",
    "Metric",
    "Institution",
    "Concept",
}


def _safe_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except Exception:
        return []
    return []


def _dump_list(values: list[str]) -> str:
    uniq = []
    seen = set()
    for v in values:
        s = str(v).strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    return json.dumps(uniq, ensure_ascii=False)


class GraphAgent(BaseAgent):
    name = "graph"

    async def run(self, input: dict) -> dict:
        paper_id = str(input["paper_id"])
        r = await self.db.execute(select(Paper).where(Paper.id == paper_id))
        paper = r.scalar_one_or_none()
        if paper is None:
            raise ValueError(f"Paper 不存在: {paper_id}")

        text = self._prepare_text(paper)
        entities_raw, relations_raw = await self._extract_graph(paper_id, text)
        entity_map = await self._merge_entities(entities_raw, paper_id)
        merged_relations = await self._merge_relations(
            relations_raw, entity_map, paper_id
        )

        return {
            "paper_id": paper_id,
            "entities_new": len(entity_map),
            "relations": merged_relations,
        }

    def _prepare_text(self, paper: Paper) -> str:
        chunks = [
            f"Title: {(paper.title or '').strip()}",
            f"Abstract: {(paper.abstract or '').strip()}",
        ]
        if paper.analysis_summary:
            chunks.append(f"Analysis: {paper.analysis_summary.strip()}")

        local_path = (paper.local_path or "").strip()
        if local_path:
            path = Path(local_path)
            if path.is_file():
                try:
                    reader = PdfReader(str(path))
                    pages = []
                    for i in range(min(3, len(reader.pages))):
                        txt = reader.pages[i].extract_text() or ""
                        txt = re.sub(r"\s+", " ", txt).strip()
                        if txt:
                            pages.append(txt)
                    if pages:
                        chunks.append("PDF Preview: " + "\n".join(pages))
                except Exception as e:
                    self.log(f"读取 PDF 失败，降级到摘要: {e}")
        final_text = "\n\n".join(c for c in chunks if c.strip())
        return final_text[:4000]

    async def _extract_graph(
        self, paper_id: str, text: str
    ) -> tuple[list[dict], list[dict]]:
        prompt = """
你是学术知识图谱构建专家。分析以下学术文本，提取重要实体和它们之间的关系。

文本：
{text}

提取规则：
1. 实体类型只能从以下选择：Method（方法/模型/算法）、Dataset（数据集）、Task（任务/问题）、Metric（评估指标）、Institution（机构/实验室）、Concept（核心概念）
2. 只提取对理解这篇论文核心贡献真正重要的实体，忽略泛泛的词汇
3. importance_score：0.9-1.0=论文核心贡献，0.7-0.9=重要支撑，0.5-0.7=相关背景，低于0.5不要提取
4. 实体名称使用英文原名（如果原文是英文），或中英文对照
5. 关系类型由你自由决定，但要简洁（2-6个字），如"使用"/"优于"/"基于"/"提出"/"评测于"
6. evidence 填写原文中支撑该关系的关键句子（不超过50字）

严格输出 JSON，不要其他文字：
{{
  "entities": [
    {{
      "name": "实体名",
      "type": "Method|Dataset|Task|Metric|Institution|Concept",
      "importance_score": 0.85,
      "aliases": ["别名1", "别名2"],
      "description": "一句话描述"
    }}
  ],
  "relations": [
    {{
      "source": "实体名A",
      "target": "实体名B",
      "relation_type": "使用",
      "evidence": "原文支撑句子"
    }}
  ]
}}
"""
        try:
            llm = get_llm_provider()
            response = await llm.chat(
                [{"role": "user", "content": prompt.format(text=text)}]
            )
            parsed = self._parse_json_payload(response)
            entities = parsed.get("entities", [])
            relations = parsed.get("relations", [])
            if not isinstance(entities, list) or not isinstance(relations, list):
                return ([], [])
            return (
                [x for x in entities if isinstance(x, dict)],
                [x for x in relations if isinstance(x, dict)],
            )
        except Exception as e:
            self.log(f"图谱提取失败 {paper_id}: {e}")
            return ([], [])

    def _parse_json_payload(self, text: str) -> dict[str, Any]:
        t = text.strip()
        if t.startswith("```"):
            t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.IGNORECASE)
            t = re.sub(r"\s*```$", "", t)
        return json.loads(t)

    def _normalize_name(self, name: str) -> str:
        n = re.sub(r"\s+", " ", (name or "").strip())
        if not n:
            return ""
        if len(n) <= 1:
            return n.upper()
        return n[0].upper() + n[1:]

    async def _merge_entities(
        self, entities_raw: list[dict], paper_id: str
    ) -> dict[str, str]:
        entity_map: dict[str, str] = {}
        for raw in entities_raw:
            name = self._normalize_name(str(raw.get("name") or ""))
            entity_type = str(raw.get("type") or "").strip()
            if (
                not name
                or entity_type not in ALLOWED_ENTITY_TYPES
                or float(raw.get("importance_score", 0.0)) < 0.5
            ):
                continue

            aliases_raw = raw.get("aliases", [])
            aliases = []
            if isinstance(aliases_raw, list):
                aliases = [
                    self._normalize_name(str(x)) for x in aliases_raw if str(x).strip()
                ]
            aliases = [a for a in aliases if a and a.lower() != name.lower()]
            description = str(raw.get("description") or "").strip() or None
            score = min(1.0, max(0.0, float(raw.get("importance_score", 0.6))))

            r = await self.db.execute(select(GraphEntity))
            candidates = list(r.scalars().all())
            matched: GraphEntity | None = None
            name_lc = name.lower()
            for c in candidates:
                if (c.name or "").lower() == name_lc:
                    matched = c
                    break
                old_aliases = _safe_json_list(c.aliases)
                if any(a.lower() == name_lc for a in old_aliases):
                    matched = c
                    break

            if matched:
                old_aliases = _safe_json_list(matched.aliases)
                old_papers = _safe_json_list(matched.paper_ids)
                matched.aliases = _dump_list(old_aliases + aliases + [name])
                matched.paper_ids = _dump_list(old_papers + [paper_id])
                matched.importance_score = max(
                    float(matched.importance_score or 0.0), score
                )
                if description and not matched.description:
                    matched.description = description
                matched.updated_at = datetime.now(UTC)
                entity_id = matched.id
            else:
                e = GraphEntity(
                    name=name,
                    type=entity_type,
                    aliases=_dump_list(aliases),
                    importance_score=score,
                    paper_ids=_dump_list([paper_id]),
                    description=description,
                )
                self.db.add(e)
                await self.db.flush()
                entity_id = e.id

            entity_map[name] = entity_id
            for alias in aliases:
                entity_map[alias] = entity_id
        await self.db.commit()
        return entity_map

    async def _merge_relations(
        self, relations_raw: list[dict], entity_map: dict[str, str], paper_id: str
    ) -> int:
        merged_count = 0
        for raw in relations_raw:
            source = self._normalize_name(str(raw.get("source") or ""))
            target = self._normalize_name(str(raw.get("target") or ""))
            relation_type = str(raw.get("relation_type") or "").strip()[:64]
            evidence = str(raw.get("evidence") or "").strip()[:100]
            if not source or not target or not relation_type:
                continue
            source_id = entity_map.get(source)
            target_id = entity_map.get(target)
            if not source_id or not target_id:
                continue

            stmt = select(GraphRelation).where(
                GraphRelation.source_id == source_id,
                GraphRelation.target_id == target_id,
                GraphRelation.relation_type == relation_type,
            )
            r = await self.db.execute(stmt)
            rel = r.scalar_one_or_none()
            if rel:
                rel.weight = float(rel.weight or 1.0) + 1.0
                old_papers = _safe_json_list(rel.paper_ids)
                old_evidence = _safe_json_list(rel.evidence)
                next_evidence = old_evidence
                if evidence and evidence not in old_evidence:
                    next_evidence = (old_evidence + [evidence])[:3]
                rel.paper_ids = _dump_list(old_papers + [paper_id])
                rel.evidence = _dump_list(next_evidence)
            else:
                rel = GraphRelation(
                    source_id=source_id,
                    target_id=target_id,
                    relation_type=relation_type,
                    weight=1.0,
                    evidence=_dump_list([evidence] if evidence else []),
                    paper_ids=_dump_list([paper_id]),
                )
                self.db.add(rel)
            merged_count += 1

        await self.db.commit()
        return merged_count
