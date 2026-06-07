from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class CitationNode(BaseModel):
    openalex_id: str
    title: str
    year: Optional[int] = None
    authors: list[str] = []
    doi: Optional[str] = None
    cited_by_count: int = 0
    relation: str  # seed | reference | citation | related
    in_library: bool = False
    paper_id: Optional[str] = None  # 命中库内文献时


class CitationEdge(BaseModel):
    source: str
    target: str
    type: str  # reference | citation | related


class CitationGraphOut(BaseModel):
    seed_id: str
    seed: CitationNode
    nodes: list[CitationNode]
    edges: list[CitationEdge]


class AddCitationBody(BaseModel):
    title: str
    doi: Optional[str] = None
    openalex_id: Optional[str] = None
    year: Optional[int] = None
    authors: list[str] = []


class AddCitationOut(BaseModel):
    paper_id: str
    task_id: str
    status: str
