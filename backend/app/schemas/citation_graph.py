from __future__ import annotations

from pydantic import BaseModel


class CitationNode(BaseModel):
    openalex_id: str
    title: str
    year: int | None = None
    authors: list[str] = []
    doi: str | None = None
    cited_by_count: int = 0
    relation: str  # seed | reference | citation | related（主关系）
    relations: list[str] = []  # 一个节点可能同时是 A 的参考、B 的被引
    in_library: bool = False
    paper_id: str | None = None  # 命中库内文献时
    is_seed: bool = False  # 主种子或用户展开的种子
    venue: str | None = None
    abstract: str | None = None
    oa_url: str | None = None  # 开放获取全文/PDF 直链
    work_type: str | None = None
    ref_count: int = 0


class CitationEdge(BaseModel):
    source: str
    target: str
    type: str  # reference | citation | related | similar
    weight: float = 1.0
    coupling: float | None = None  # 文献耦合分量（similar 边）
    cocitation: int | None = None  # 共被引次数（similar 边）


class SeedCandidate(BaseModel):
    openalex_id: str
    title: str
    year: int | None = None
    authors: list[str] = []
    doi: str | None = None
    cited_by_count: int = 0
    score: float = 0.0


class CitationGraphOut(BaseModel):
    seed_id: str
    seed: CitationNode
    seed_ids: list[str] = []
    nodes: list[CitationNode]
    edges: list[CitationEdge]
    # 种子解析可信度：DOI 命中 = 1.0；标题回退给相似度，低于阈值时前端提示改选
    seed_confidence: float = 1.0
    seed_resolved_by: str = "doi"  # explicit | doi | title | none
    seed_candidates: list[SeedCandidate] = []


class AddCitationBody(BaseModel):
    title: str
    doi: str | None = None
    openalex_id: str | None = None
    year: int | None = None
    authors: list[str] = []


class AddCitationOut(BaseModel):
    paper_id: str
    task_id: str
    status: str


class BatchAddBody(BaseModel):
    items: list[AddCitationBody] = []


class BatchAddResult(BaseModel):
    openalex_id: str | None = None
    title: str
    ok: bool
    paper_id: str | None = None
    task_id: str | None = None
    error: str | None = None


class BatchAddOut(BaseModel):
    added: int
    failed: int
    results: list[BatchAddResult]
