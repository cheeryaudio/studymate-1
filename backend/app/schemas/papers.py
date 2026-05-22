# 文献 API 的 Pydantic 模型。

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.paper import PaperStatus


class PaperOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    authors: Optional[str] = None
    abstract: Optional[str] = None
    doi: Optional[str] = None
    arxiv_id: Optional[str] = None
    url: Optional[str] = None
    source: Optional[str] = None
    local_path: Optional[str] = None
    status: str
    relevance_score: Optional[float] = None
    analysis_summary: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PaperListResponse(BaseModel):
    items: list[PaperOut]
    total: int
    page: int
    page_size: int


class ImportPapersResponse(BaseModel):
    items: list[PaperOut]


class PaperTextOut(BaseModel):
    paper_id: str
    title: str
    content: str
    char_count: int
    has_references_truncated: bool = False


class PaperTranslationOut(BaseModel):
    paper_id: str
    status: str
    source_lang: str = "auto"
    target_lang: str = "zh"
    mode: str = "free"
    content: Optional[str] = None
    char_count: Optional[int] = None
    error_message: Optional[str] = None
    updated_at: Optional[datetime] = None


class PaperStatusPatchBody(BaseModel):
    status: PaperStatus
    reason: Optional[str] = None


class DeletePaperResponse(BaseModel):
    success: bool = True
